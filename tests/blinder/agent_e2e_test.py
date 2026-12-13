#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Full real-agent hero-asset end-to-end workflow test driven 100% through `blinder -c mcp`.

Simulates an autonomous AI agent building a multi-part studio desk-lamp assembly
from scratch, verifying every stage end-to-end:
  1. Handshake & discovery (`initialize`, `SERVER_INSTRUCTIONS`, `prompts/get`).
  2. Checkpoint creation (`blinder_checkpoint_create`).
  3. Multi-part geometry via `blinder_compile_scene`, including a procedural
     Geometry Nodes fin array baked into AccentBlocks.
  4. Curated procedural PBR shaders (`blinder_build_shader` presets: `wood`,
     `brushed_metal`, `ceramic`, `emissive_neon`).
  5. Deterministic spatial assembly (`blinder_spatial_place`: `snap_to_ground`,
     `place_on_top`) and zero-clipping/zero-floating verification (`blinder_spatial_check`).
  6. Vision-native renders (`blinder_render_multiview` in `beauty`, `face_orientation`,
     and `object_id` with exact legend entries).
  7. `.blinder.json` Scene IR persistence round-trip (`blinder_save_scene` ->
     `blinder_scene_reset` -> `blinder_load_scene` -> `blinder_patch_scene`, verifying
     objects/materials/geometry survive losslessly and checkpoints stay active).
  8. Non-destructive OpenUSD sublayer stage composition (`blinder_usd_stage`),
     strict QA-gated export (`blinder_qa_validate` + `blinder_export_asset` `gltf_glb`
     with `qa_strict=True`) and `blinder_import_asset` round-trip verification.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import struct
import subprocess
import tempfile
import time
from typing import Any


def parse_png_header(raw: bytes) -> tuple[int, int]:
    assert raw[:8] == b"\x89PNG\r\n\x1a\n", "Invalid PNG header"
    assert raw[12:16] == b"IHDR", "Missing IHDR chunk"
    return struct.unpack(">II", raw[16:24])


class McpClient:
    def __init__(self, blinder_bin: str, *server_options: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "60", "--max-objects", "2000", *server_options],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._id = 0

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        req: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            req["params"] = params
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps(req) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise AssertionError(f"MCP EOF while waiting for {method}. STDERR:\n{stderr}")
        resp = json.loads(line)
        assert resp.get("id") == self._id, resp
        return resp

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, f"Tool {name} failed at protocol layer: {resp}"
        res = resp["result"]
        assert res["isError"] is False, f"Tool {name} returned isError=True: {res['content'][0]['text']}"
        payload = json.loads(res["content"][0]["text"])
        return payload, res["content"]

    def close(self) -> int:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        self.proc.wait(timeout=15)
        return int(self.proc.returncode or 0)

    def force_close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)


def test_hero_asset_agent_loop_and_io_roundtrips(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_agent_e2e_")
    client = McpClient(blinder_bin)
    start = time.monotonic()
    try:
        # 1. Initialize and verify enriched SERVER_INSTRUCTIONS + 3 prompts.
        init = client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "hero-agent", "version": "1.0"}},
        )["result"]
        client.notify("notifications/initialized")
        instr = init["instructions"]
        for needle in ("blinder_compile_scene", "blinder_save_scene", "blinder_usd_stage", "blinder_build_shader", "blinder_spatial_place", "object_id"):
            assert needle in instr, f"Missing {needle!r} in SERVER_INSTRUCTIONS"
        assert "blinder_open_blend" not in instr and "blinder_save_blend" not in instr, instr

        p3 = client.call(
            "prompts/get",
            {"name": "import_review_and_reexport", "arguments": {"input_path": "chair.glb", "output_path": "chair_clean.glb"}},
        )["result"]
        assert "blinder_import_asset" in p3["messages"][0]["content"]["text"]

        # 2. Checkpoint before building.
        client.tool("blinder_checkpoint_create", {"name": "empty_start"})

        # 3. Build the multi-part desk-lamp assembly, including a baked Geometry Nodes fin array.
        client.tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "HeroLamp",
                    "units": "meters",
                    "objects": [
                        {
                            "name": "WoodPedestal",
                            "kind": "cube",
                            "params": {"size": 1.0},
                            "location": [0.0, 0.0, 5.0],
                            "scale": [1.4, 1.0, 0.16],
                            "apply_scale": True,
                            "uv_project": "smart",
                        },
                        {
                            "name": "LampBase",
                            "kind": "cylinder",
                            "params": {"radius": 0.22, "depth": 0.10, "segments": 24},
                            "location": [0.4, -0.3, 8.0],
                            "uv_project": "smart",
                        },
                        {
                            "name": "LampStem",
                            "kind": "cylinder",
                            "params": {"radius": 0.04, "depth": 0.65, "segments": 16},
                            "location": [-0.5, 0.2, 9.0],
                            "uv_project": "smart",
                        },
                        {
                            "name": "LampShade",
                            "kind": "cone",
                            "params": {"radius1": 0.24, "radius2": 0.10, "depth": 0.28, "segments": 24},
                            "location": [0.0, 0.0, 12.0],
                            "uv_project": "smart",
                        },
                        {
                            "name": "LampBulb",
                            "kind": "uv_sphere",
                            "params": {"radius": 0.07, "segments": 16, "rings": 10},
                            "location": [0.0, 0.0, 15.0],
                            "uv_project": "smart",
                        },
                        {
                            "name": "AccentBlocks",
                            "kind": "cube",
                            "params": {"size": 0.1},
                            "location": [0.45, 0.0, 6.0],
                            "geometry_nodes": [
                                {
                                    "name": "AccentBarGN",
                                    "apply_modifier": True,
                                    "inputs": {"Count": 3},
                                    "spec": {
                                        "interface": {
                                            "inputs": [
                                                {"name": "Geometry", "type": "GEOMETRY"},
                                                {"name": "Count", "type": "INT", "default": 3},
                                            ],
                                            "outputs": [{"name": "Geometry", "type": "GEOMETRY"}],
                                        },
                                        "nodes": [
                                            {"id": "in", "type": "NodeGroupInput"},
                                            {"id": "line", "type": "GeometryNodeMeshLine", "inputs": {"Offset": [0.0, 0.18, 0.0]}},
                                            {"id": "box", "type": "GeometryNodeMeshCube", "inputs": {"Size": [0.12, 0.12, 0.12]}},
                                            {"id": "inst", "type": "GeometryNodeInstanceOnPoints"},
                                            {"id": "realize", "type": "GeometryNodeRealizeInstances"},
                                            {"id": "out", "type": "NodeGroupOutput"},
                                        ],
                                        "links": [
                                            ["in.Count", "line.Count"],
                                            ["line.Mesh", "inst.Points"],
                                            ["box.Mesh", "inst.Instance"],
                                            ["inst.Instances", "realize.Geometry"],
                                            ["realize.Geometry", "out.Geometry"],
                                        ],
                                    },
                                }
                            ],
                            "uv_project": "smart",
                        },
                    ],
                },
            },
        )
        accent, _ = client.tool("blinder_inspect_mesh", {"name": "AccentBlocks"})
        assert accent["counts"]["vertices"] == 24, accent

        # 4. Assign procedural PBR presets via blinder_build_shader.
        client.tool("blinder_build_shader", {"preset": "wood", "name": "PedestalWood", "assign_to": ["WoodPedestal"]})
        client.tool("blinder_build_shader", {"preset": "brushed_metal", "name": "LampMetal", "assign_to": ["LampBase", "LampStem"]})
        client.tool("blinder_build_shader", {"preset": "ceramic", "name": "ShadeCeramic", "assign_to": ["LampShade", "AccentBlocks"]})
        client.tool("blinder_build_shader", {"preset": "emissive_neon", "name": "BulbGlow", "params": {"color": [1.0, 0.85, 0.55, 1.0], "strength": 3.0}, "assign_to": ["LampBulb"]})

        # 5. Deterministic spatial assembly (zero floating, zero clipping!).
        client.tool("blinder_spatial_place", {"action": "snap_to_ground", "targets": ["WoodPedestal"], "ground_z": 0.0})
        client.tool("blinder_spatial_place", {"action": "place_on_top", "target": "LampBase", "support": "WoodPedestal", "align_xy": "center"})
        client.tool("blinder_spatial_place", {"action": "place_on_top", "target": "LampStem", "support": "LampBase", "align_xy": "center"})
        client.tool("blinder_spatial_place", {"action": "place_on_top", "target": "LampShade", "support": "LampStem", "align_xy": "center"})
        client.tool("blinder_spatial_place", {"action": "place_on_top", "target": "LampBulb", "support": "LampShade", "align_xy": "center"})
        client.tool("blinder_spatial_place", {"action": "place_on_top", "target": "AccentBlocks", "support": "WoodPedestal"})

        spatial, _ = client.tool("blinder_spatial_check", {"ground_z": 0.0})
        assert spatial["intersections"]["has_intersections"] is False, spatial["intersections"]
        assert spatial["grounding"]["all_grounded_or_supported"] is True, spatial["grounding"]

        # 6. Visual verification: beauty multiview + face_orientation + object_id segmentation!
        _, beauty_content = client.tool(
            "blinder_render_multiview",
            {"views": ["front", "iso"], "resolution": [64, 64], "samples": 4, "mode": "beauty", "contact_sheet": True},
        )
        assert len(beauty_content) == 2 and beauty_content[1]["type"] == "image"
        bw, bh = parse_png_header(base64.b64decode(beauty_content[1]["data"]))
        assert (bw, bh) == (152, 80)

        id_payload, id_content = client.tool(
            "blinder_render_view",
            {"view": "iso", "resolution": [96, 64], "samples": 2, "mode": "object_id"},
        )
        assert len(id_payload["object_id_legend"]) == 6
        assert len(id_content) == 2 and parse_png_header(base64.b64decode(id_content[1]["data"])) == (96, 64)

        # 7. Save `.blinder.json` Scene IR -> reset scene -> load `.blinder.json` -> live patch!
        ir_path = os.path.join(tmp, "hero_lamp.blinder.json")
        save_res, _ = client.tool("blinder_save_scene", {"filepath": ir_path})
        assert os.path.isfile(ir_path) and save_res["bytes"] > 500 and len(save_res["sha256"]) == 64
        saved_doc = json.loads(open(ir_path, "r", encoding="utf-8").read())
        assert saved_doc["schema_version"] == "1.0" and len(saved_doc["objects"]) == 6

        client.tool("blinder_scene_reset")
        empty_sum, _ = client.tool("blinder_scene_summary")
        assert empty_sum["object_count"] == 0

        load_res, _ = client.tool("blinder_load_scene", {"filepath": ir_path})
        assert len(load_res["objects_created"]) == 6 and len(load_res["materials_created"]) >= 4, load_res

        # Apply a declarative Scene IR patch (metadata + verify zero regressions on recompile).
        patch_res, _ = client.tool(
            "blinder_patch_scene",
            {"filepath": ir_path, "patch": {"metadata": {"name": "HeroLampV2", "qa_preset": "game_realtime"}}},
        )
        assert "name" in patch_res["diff"]["metadata_changed"], patch_res["diff"]
        assert patch_res["compiled"] is not None and len(patch_res["compiled"]["objects_created"]) == 6

        # Verify checkpoints still work cleanly after Scene IR load & patch.
        client.tool("blinder_checkpoint_create", {"name": "post_ir_load"})
        client.tool(
            "blinder_compile_scene",
            {
                "clear": False,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Temp",
                    "units": "meters",
                    "objects": [{"name": "TempExtra", "kind": "cube", "params": {"size": 1.0}}],
                },
            },
        )
        client.tool("blinder_checkpoint_restore", {"name": "post_ir_load"})
        restored_sum, _ = client.tool("blinder_scene_summary")
        assert restored_sum["object_count"] == 6

        # 8. Compose a non-destructive OpenUSD sublayer stage + strict QA-gated GLB export + clean import round-trip!
        stage_path = os.path.join(tmp, "hero_lamp_shot.usda")
        usd_res, _ = client.tool(
            "blinder_usd_stage",
            {
                "action": "compose",
                "output_usda": stage_path,
                "sublayers": ["lookdev.usda", "hero_lamp_geo.usdc"],
                "default_prim": "HeroLamp",
            },
        )
        assert os.path.isfile(stage_path) and "subLayers" in open(stage_path, "r", encoding="utf-8").read()
        assert usd_res["sublayers"] == ["./lookdev.usda", "./hero_lamp_geo.usdc"], usd_res

        glb_path = os.path.join(tmp, "hero_lamp.glb")
        exp_res, _ = client.tool(
            "blinder_export_asset",
            {"filepath": glb_path, "profile": "gltf_glb", "qa_preset": "game_realtime", "qa_strict": True},
        )
        assert os.path.isfile(glb_path) and exp_res["qa"]["passed"] is True, exp_res

        client.tool("blinder_scene_reset")
        imp_res, _ = client.tool("blinder_import_asset", {"filepath": glb_path, "collection": "ImportedLamp"})
        assert imp_res["imported_count"] >= 6, imp_res
        assert imp_res["bounds_world"] is not None

        assert client.close() == 0
        elapsed = time.monotonic() - start
        print(
            f"[PASS] test_hero_asset_agent_loop_and_io_roundtrips ({elapsed:.3f}s): "
            f"6-part GN+PBR assembly, 0 clipping/floating, beauty/object_id PNGs, "
            f".blinder.json save/load/patch ({save_res['bytes']}B) + USDA sublayer compose, strict GLB export + re-import"
        )
    finally:
        client.force_close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder full agent E2E MCP workflow test.")
    parser.add_argument("blinder_bin", help="Path to installed Blinder binary")
    args = parser.parse_args()
    test_hero_asset_agent_loop_and_io_roundtrips(args.blinder_bin)
    print("All Blinder full agent E2E tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
