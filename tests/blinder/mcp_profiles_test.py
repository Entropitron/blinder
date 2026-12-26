#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP tool profiles, on-demand discovery, and schema compaction.

Usage:
    python3 tests/blinder/mcp_profiles_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from typing import Any

# Reuse the stdio client from the existing MCP suite.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mcp_test import StdioJsonRpcClient  # noqa: E402


PROFILE_NAMES = ("core", "cad", "character", "lookdev", "game", "video")
VALID_PROFILES = ("full",) + PROFILE_NAMES

DOMAIN_TOOLS = {
    "core": ("blinder_scene_summary", "blinder_render_view", "blinder_export_asset", "blinder_discover_tools", "blinder_diff_scene", "blinder_visual_qa"),
    "cad": ("blinder_solid_create", "blinder_solid_boolean", "blinder_solid_sketch", "blinder_assembly_check", "blinder_solid_export_step"),
    "character": ("blinder_gnm_head", "blinder_gnm_lipsync", "blinder_groom", "blinder_autorig", "blinder_sculpt"),
    "lookdev": ("blinder_material_ball", "blinder_build_shader", "blinder_generate_image", "blinder_render_video", "blinder_edit_video", "blinder_mux_audio", "blinder_visual_qa"),
    "game": ("blinder_retopo", "blinder_uv_pipeline", "blinder_bake_cage", "blinder_generate_image", "blinder_derive_gltf", "blinder_collision"),
    "video": ("blinder_animate", "blinder_render_video", "blinder_edit_video", "blinder_mux_audio", "blinder_setup_lighting"),
}

OUT_OF_CORE = "blinder_providers"


def _initialize(client: StdioJsonRpcClient) -> None:
    init = client.call(
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "blinder-mcp-profiles", "version": "1.0"},
        },
    )
    assert "result" in init, init
    client.notify("notifications/initialized")


def _list_tools(client: StdioJsonRpcClient) -> list[dict[str, Any]]:
    resp = client.call("tools/list")
    assert "result" in resp, resp
    tools = resp["result"]["tools"]
    assert isinstance(tools, list) and tools, resp
    return tools


def _tool_payload(result: dict[str, Any]) -> dict[str, Any]:
    assert result.get("isError") is False, result
    return json.loads(result["content"][0]["text"])


def _schema_signature(node: Any) -> Any:
    """Keep the JSON Schema fields compaction must preserve."""
    if isinstance(node, dict):
        kept: dict[str, Any] = {}
        for key in (
            "type",
            "required",
            "enum",
            "minimum",
            "maximum",
            "exclusiveMinimum",
            "exclusiveMaximum",
            "minItems",
            "maxItems",
            "minLength",
            "maxLength",
        ):
            if key in node:
                kept[key] = node[key]
        if "items" in node:
            kept["items"] = _schema_signature(node["items"])
        if "properties" in node and isinstance(node["properties"], dict):
            kept["properties"] = {
                name: _schema_signature(schema) for name, schema in node["properties"].items()
            }
        for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
            if key in node:
                kept[key] = _schema_signature(node[key])
        return kept
    if isinstance(node, list):
        return [_schema_signature(item) for item in node]
    return node


def _serialized_size(tools: list[dict[str, Any]]) -> int:
    return len(json.dumps(tools, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def test_default_lists_full_catalog(blinder_bin: str) -> None:
    start = time.monotonic()
    client = StdioJsonRpcClient(blinder_bin, "mcp")
    try:
        _initialize(client)
        tools = _list_tools(client)
        names = [tool["name"] for tool in tools]
        assert len(names) == len(set(names)), "Duplicate MCP tool names"
        assert len(tools) == 259, f"Expected 259 MCP tools, got {len(tools)}"
        assert "blinder_discover_tools" in names
        inspect = next(tool for tool in tools if tool["name"] == "blinder_inspect_mesh")
        description = inspect["inputSchema"]["properties"]["name"]["description"]
        assert isinstance(description, str) and len(description) > 0, inspect
        assert "annotations" in inspect
        print(
            f"[PASS] test_default_lists_full_catalog ({time.monotonic() - start:.3f}s): "
            f"{len(tools)} tools, full schemas"
        )
    finally:
        client.force_close()


def test_named_profiles_are_valid_subsets(blinder_bin: str) -> None:
    start = time.monotonic()
    baseline = StdioJsonRpcClient(blinder_bin, "mcp")
    try:
        _initialize(baseline)
        full_tools = _list_tools(baseline)
        full_names = {tool["name"] for tool in full_tools}
    finally:
        baseline.force_close()

    listed: dict[str, set[str]] = {}
    for profile in PROFILE_NAMES:
        client = StdioJsonRpcClient(blinder_bin, "mcp", ["--profile", profile])
        try:
            _initialize(client)
            tools = _list_tools(client)
            names = {tool["name"] for tool in tools}
            unknown = sorted(names - full_names)
            assert not unknown, f"{profile} lists unregistered tools: {unknown}"
            assert names < full_names, f"{profile} is not a strict subset of full"
            assert "blinder_discover_tools" in names, profile
            missing = [name for name in DOMAIN_TOOLS[profile] if name not in names]
            assert not missing, f"{profile} missing domain tools: {missing}"
            if profile == "core":
                assert 35 <= len(names) <= 45, f"core profile size {len(names)} is outside 35-45"
                assert "blinder_diff_scene" in names
                assert "blinder_visual_qa" in names
                assert OUT_OF_CORE not in names
            if profile == "lookdev":
                assert "blinder_visual_qa" in names
            listed[profile] = names
        finally:
            client.force_close()

    union_client = StdioJsonRpcClient(blinder_bin, "mcp", ["--profile", "cad,lookdev"])
    try:
        _initialize(union_client)
        union_names = {tool["name"] for tool in _list_tools(union_client)}
        expected = listed["cad"] | listed["lookdev"]
        assert union_names == expected, f"cad,lookdev mismatch: {union_names ^ expected}"
        assert "blinder_solid_create" in union_names
        assert "blinder_material_ball" in union_names
        assert "blinder_gnm_lipsync" not in union_names
    finally:
        union_client.force_close()

    print(
        f"[PASS] test_named_profiles_are_valid_subsets ({time.monotonic() - start:.3f}s): "
        + ", ".join(f"{name}={len(listed[name])}" for name in PROFILE_NAMES)
    )


def test_invalid_profile_fails_cleanly(blinder_bin: str) -> None:
    start = time.monotonic()
    proc = subprocess.run(
        [blinder_bin, "-c", "mcp", "--profile", "nope"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    text = proc.stdout + proc.stderr
    assert proc.returncode != 0, text
    assert "nope" in text, text
    for name in VALID_PROFILES:
        assert name in text, text
    print(f"[PASS] test_invalid_profile_fails_cleanly ({time.monotonic() - start:.3f}s)")


def test_compact_schemas_shrink_payload(blinder_bin: str) -> None:
    start = time.monotonic()
    full_client = StdioJsonRpcClient(blinder_bin, "mcp")
    compact_client = StdioJsonRpcClient(blinder_bin, "mcp", ["--compact-schemas"])
    try:
        _initialize(full_client)
        _initialize(compact_client)
        full_tools = _list_tools(full_client)
        compact_tools = _list_tools(compact_client)
        full_by_name = {tool["name"]: tool for tool in full_tools}
        compact_by_name = {tool["name"]: tool for tool in compact_tools}
        assert set(full_by_name) == set(compact_by_name)
        full_size = _serialized_size(full_tools)
        compact_size = _serialized_size(compact_tools)
        reduction = 1.0 - (compact_size / full_size)
        assert reduction >= 0.35, (
            f"compact schemas reduced tools/list by {reduction:.1%} "
            f"({full_size} -> {compact_size}); need >= 35%"
        )
        for name, full_tool in full_by_name.items():
            compact_tool = compact_by_name[name]
            assert compact_tool["description"], name
            assert compact_tool["description"] == compact_tool["description"].strip()
            assert _schema_signature(full_tool["inputSchema"]) == _schema_signature(
                compact_tool["inputSchema"]
            ), name
        print(
            f"[PASS] test_compact_schemas_shrink_payload ({time.monotonic() - start:.3f}s): "
            f"{reduction:.1%} reduction ({full_size} -> {compact_size} bytes)"
        )
        return reduction, full_size, compact_size
    finally:
        full_client.force_close()
        compact_client.force_close()


def test_discover_and_strict_profile(blinder_bin: str) -> None:
    start = time.monotonic()
    client = StdioJsonRpcClient(blinder_bin, "mcp", ["--profile", "core"])
    try:
        _initialize(client)
        listed = {tool["name"] for tool in _list_tools(client)}
        assert OUT_OF_CORE not in listed
        found = _tool_payload(
            client.call_tool(
                "blinder_discover_tools",
                {"query": "providers", "include_schema": True},
            )
        )
        match = next(tool for tool in found["tools"] if tool["name"] == OUT_OF_CORE)
        assert "inputSchema" in match and match["inputSchema"]["type"] == "object", match
        prefixed = _tool_payload(
            client.call_tool("blinder_discover_tools", {"prefix": "blinder_solid_", "profile": "cad"})
        )
        assert prefixed["count"] >= 1
        assert all(tool["name"].startswith("blinder_solid_") for tool in prefixed["tools"])

        allowed = client.call_tool(OUT_OF_CORE, {})
        assert allowed.get("isError") is False, allowed
    finally:
        client.force_close()

    strict = StdioJsonRpcClient(blinder_bin, "mcp", ["--profile", "core", "--strict-profile"])
    try:
        _initialize(strict)
        blocked = strict.call_tool(OUT_OF_CORE, {})
        assert blocked.get("isError") is True, blocked
        payload = json.loads(blocked["content"][0]["text"])
        assert "outside the active MCP profile" in payload["error"], payload
        still = strict.call_tool("blinder_discover_tools", {"prefix": "blinder_providers"})
        assert still.get("isError") is False, still
    finally:
        strict.force_close()

    print(f"[PASS] test_discover_and_strict_profile ({time.monotonic() - start:.3f}s)")


def test_compact_profile_filters_blinder_discover(blinder_bin: str) -> None:
    start = time.monotonic()
    client = StdioJsonRpcClient(
        blinder_bin,
        "mcp",
        ["--compact", "--profile", "cad", "--strict-profile", "--no-python"],
    )
    try:
        _initialize(client)
        names = {tool["name"] for tool in _list_tools(client)}
        assert names == {"blinder_discover", "blinder_invoke"}, names

        listed = json.loads(client.call_tool("blinder_discover")["content"][0]["text"])["operations"]
        assert "blinder_solid_create" in listed, listed
        assert "blinder_scene_summary" in listed, listed
        assert "blinder_gnm_lipsync" not in listed, listed
        assert "blinder_providers" not in listed, listed

        found = json.loads(client.call_tool("blinder_discover", {"query": "gnm lipsync"})["content"][0]["text"])
        assert "blinder_gnm_lipsync" not in found, found
        ranked = json.loads(client.call_tool("blinder_discover", {"query": "solid create"})["content"][0]["text"])
        ranked_names = list(ranked)
        assert "blinder_solid_create" in ranked_names, ranked
        assert ranked_names[0] == "blinder_solid_create" or "blinder_solid_create" in ranked_names[:5], ranked_names

        exact_out = json.loads(
            client.call_tool("blinder_discover", {"query": "blinder_gnm_lipsync"})["content"][0]["text"]
        )
        assert exact_out.get("filtered") is True, exact_out
        assert exact_out.get("operations") == [], exact_out
        assert "inputSchema" not in exact_out, exact_out

        exact_in = json.loads(
            client.call_tool("blinder_discover", {"query": "blinder_solid_create"})["content"][0]["text"]
        )
        assert exact_in["name"] == "blinder_solid_create", exact_in
        assert "inputSchema" in exact_in, exact_in

        prefixed = json.loads(
            client.call_tool("blinder_discover", {"prefix": "blinder_solid_"})["content"][0]["text"]
        )["operations"]
        assert prefixed and all(name.startswith("blinder_solid_") for name in prefixed), prefixed

        profiled = json.loads(
            client.call_tool("blinder_discover", {"profile": "cad", "prefix": "blinder_solid_"})["content"][0]["text"]
        )["operations"]
        assert profiled == prefixed, (profiled, prefixed)

        blocked = client.call_tool("blinder_invoke", {"operation": "blinder_gnm_lipsync", "arguments": {}})
        assert blocked.get("isError") is True, blocked
    finally:
        client.force_close()

    print(f"[PASS] test_compact_profile_filters_blinder_discover ({time.monotonic() - start:.3f}s)")


def test_profile_env_vars(blinder_bin: str) -> None:
    start = time.monotonic()
    env = os.environ.copy()
    env["BLINDER_MCP_PROFILE"] = "video"
    env["BLINDER_MCP_COMPACT_SCHEMAS"] = "1"
    proc = subprocess.Popen(
        [blinder_bin, "-c", "mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        env=env,
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None

        def call(method: str, params: dict[str, Any] | None = None, req_id: int = 1) -> dict[str, Any]:
            payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                payload["params"] = params
            proc.stdin.write(json.dumps(payload) + "\n")
            proc.stdin.flush()
            line = proc.stdout.readline()
            assert line, proc.stderr.read() if proc.stderr is not None else "EOF"
            return json.loads(line)

        init = call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "env", "version": "1"}},
        )
        assert "result" in init, init
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.flush()
        tools = call("tools/list", req_id=2)["result"]["tools"]
        names = {tool["name"] for tool in tools}
        assert "blinder_render_video" in names
        assert "blinder_solid_create" not in names
        inspect = next(tool for tool in tools if tool["name"] == "blinder_inspect_mesh")
        assert "description" not in inspect["inputSchema"]["properties"]["name"]
        assert "annotations" not in inspect
    finally:
        if proc.stdin is not None and not proc.stdin.closed:
            proc.stdin.close()
        proc.wait(timeout=15)
    print(f"[PASS] test_profile_env_vars ({time.monotonic() - start:.3f}s)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder MCP profile and schema compaction tests.")
    parser.add_argument("blinder_bin", help="Path to installed Blinder executable")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: Blinder binary not found: {args.blinder_bin}", file=sys.stderr)
        return 2

    test_default_lists_full_catalog(args.blinder_bin)
    test_named_profiles_are_valid_subsets(args.blinder_bin)
    test_invalid_profile_fails_cleanly(args.blinder_bin)
    test_compact_schemas_shrink_payload(args.blinder_bin)
    test_discover_and_strict_profile(args.blinder_bin)
    test_compact_profile_filters_blinder_discover(args.blinder_bin)
    test_profile_env_vars(args.blinder_bin)
    print("All Blinder MCP profile tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
