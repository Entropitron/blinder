#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Declarative pipeline DAG, cache, checkpoint branch, and fail-closed checks.

Usage:
    python3 tests/blinder/pipeline_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from typing import Any


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp"],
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
            raise AssertionError(f"EOF waiting for {method}. STDERR:\n{stderr}")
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

    def tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, resp
        return json.loads(resp["result"]["content"][0]["text"])

    def force_close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)


def _initialize(client: McpClient) -> None:
    init = client.call(
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "blinder-pipeline-test", "version": "1.0"},
        },
    )
    assert "result" in init, init
    client.notify("notifications/initialized")


def _cube_spec(name: str = "HeroCube") -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "name": "PipelineScene",
        "units": "meters",
        "objects": [{"name": name, "kind": "cube", "params": {"size": 1.0}}],
    }


def _step_map(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {step["id"]: step for step in report.get("steps", [])}


def test_dag_success(client: McpClient) -> None:
    start = time.monotonic()
    report = client.tool(
        "blinder_run_pipeline",
        {
            "steps": [
                {
                    "id": "build",
                    "tool": "blinder_compile_scene",
                    "arguments": {"clear": True, "spec": _cube_spec()},
                    "checkpoint": "after_build",
                },
                {
                    "id": "summary",
                    "tool": "blinder_scene_summary",
                    "arguments": {},
                    "depends_on": "build",
                },
            ]
        },
    )
    assert report.get("ok") is True, report
    steps = _step_map(report)
    assert steps["build"]["status"] == "ok", steps
    assert steps["summary"]["status"] == "ok", steps
    summary = steps["summary"]["result"]
    names = [obj.get("name") for obj in summary.get("objects", [])]
    assert "HeroCube" in names, summary
    print(f"[PASS] test_dag_success ({time.monotonic() - start:.3f}s)")


def test_cycle_rejection(client: McpClient) -> None:
    start = time.monotonic()
    report = client.tool(
        "blinder_run_pipeline",
        {
            "steps": [
                {
                    "id": "a",
                    "tool": "blinder_scene_summary",
                    "depends_on": "b",
                },
                {
                    "id": "b",
                    "tool": "blinder_scene_summary",
                    "depends_on": "a",
                },
            ]
        },
    )
    assert report.get("ok") is False, report
    message = str(report.get("error", {}).get("message", report))
    assert "cycle" in message.lower(), report
    print(f"[PASS] test_cycle_rejection ({time.monotonic() - start:.3f}s)")


def test_unknown_dep_and_duplicate_ids(client: McpClient) -> None:
    start = time.monotonic()
    unknown = client.tool(
        "blinder_run_pipeline",
        {
            "steps": [
                {"id": "only", "tool": "blinder_scene_summary", "depends_on": "missing"},
            ]
        },
    )
    assert unknown.get("ok") is False, unknown
    assert "unknown" in str(unknown.get("error", {}).get("message", "")).lower(), unknown

    duplicate = client.tool(
        "blinder_run_pipeline",
        {
            "steps": [
                {"id": "same", "tool": "blinder_scene_summary"},
                {"id": "same", "tool": "blinder_info"},
            ]
        },
    )
    assert duplicate.get("ok") is False, duplicate
    assert "duplicate" in str(duplicate.get("error", {}).get("message", "")).lower(), duplicate
    print(f"[PASS] test_unknown_dep_and_duplicate_ids ({time.monotonic() - start:.3f}s)")


def test_cache_hit(client: McpClient) -> None:
    start = time.monotonic()
    spec = {
        "steps": [
            {
                "id": "build",
                "tool": "blinder_compile_scene",
                "arguments": {"clear": True, "spec": _cube_spec("CacheCube")},
            },
            {
                "id": "summary",
                "tool": "blinder_scene_summary",
                "depends_on": "build",
            },
        ]
    }
    first = client.tool("blinder_run_pipeline", spec)
    assert first.get("ok") is True, first
    first_steps = _step_map(first)
    assert first_steps["build"]["cached"] is False, first
    second = client.tool("blinder_run_pipeline", spec)
    assert second.get("ok") is True, second
    second_steps = _step_map(second)
    assert second_steps["build"]["status"] == "cached", second
    assert second_steps["build"]["cached"] is True, second
    assert second_steps["summary"]["cached"] is True, second
    assert second_steps["build"]["cache_key"] == first_steps["build"]["cache_key"], (first, second)
    live = client.tool("blinder_scene_summary")
    names = [obj.get("name") for obj in live.get("objects", [])]
    assert "CacheCube" in names, live
    print(f"[PASS] test_cache_hit ({time.monotonic() - start:.3f}s)")


def test_checkpoint_branch(client: McpClient) -> None:
    start = time.monotonic()
    first = client.tool(
        "blinder_run_pipeline",
        {
            "steps": [
                {
                    "id": "build",
                    "tool": "blinder_compile_scene",
                    "arguments": {"clear": True, "spec": _cube_spec("BranchCube")},
                    "checkpoint": "after_cube",
                },
                {
                    "id": "summary",
                    "tool": "blinder_scene_summary",
                    "depends_on": "build",
                },
            ]
        },
    )
    assert first.get("ok") is True, first

    mutated = client.tool(
        "blinder_compile_scene",
        {"clear": True, "spec": _cube_spec("OtherCube")},
    )
    assert mutated.get("ok", True) is not False, mutated
    live = client.tool("blinder_scene_summary")
    names = [obj.get("name") for obj in live.get("objects", [])]
    assert "OtherCube" in names, live

    branched = client.tool(
        "blinder_run_pipeline",
        {
            "from_checkpoint": "after_cube",
            "steps": [
                {
                    "id": "build",
                    "tool": "blinder_compile_scene",
                    "arguments": {"clear": True, "spec": _cube_spec("BranchCube")},
                    "checkpoint": "after_cube",
                },
                {
                    "id": "inspect",
                    "tool": "blinder_scene_inspect",
                    "depends_on": "build",
                },
            ],
        },
    )
    assert branched.get("ok") is True, branched
    steps = _step_map(branched)
    assert steps["build"]["cached"] is True, branched
    assert steps["inspect"]["status"] == "ok", branched
    live = client.tool("blinder_scene_summary")
    names = [obj.get("name") for obj in live.get("objects", [])]
    assert "BranchCube" in names, live
    assert "OtherCube" not in names, live
    print(f"[PASS] test_checkpoint_branch ({time.monotonic() - start:.3f}s)")


def test_failed_step_stops_dependents(client: McpClient) -> None:
    start = time.monotonic()
    report = client.tool(
        "blinder_run_pipeline",
        {
            "steps": [
                {
                    "id": "build",
                    "tool": "blinder_compile_scene",
                    "arguments": {"clear": True, "spec": _cube_spec("FailCube")},
                },
                {
                    "id": "missing",
                    "tool": "blinder_inspect_mesh",
                    "arguments": {"name": "DoesNotExist"},
                    "depends_on": "build",
                },
                {
                    "id": "after",
                    "tool": "blinder_scene_summary",
                    "depends_on": "missing",
                },
            ]
        },
    )
    assert report.get("ok") is False, report
    assert report.get("failed_step") == "missing", report
    steps = _step_map(report)
    assert steps["build"]["status"] == "ok", report
    assert steps["missing"]["status"] == "failed", report
    assert steps["after"]["status"] == "blocked", report
    print(f"[PASS] test_failed_step_stops_dependents ({time.monotonic() - start:.3f}s)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder pipeline tests.")
    parser.add_argument("blinder_bin", help="Path to installed Blinder executable")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: Blinder binary not found: {args.blinder_bin}", file=sys.stderr)
        return 2

    client = McpClient(args.blinder_bin)
    try:
        _initialize(client)
        test_dag_success(client)
        test_cycle_rejection(client)
        test_unknown_dep_and_duplicate_ids(client)
        test_cache_hit(client)
        test_checkpoint_branch(client)
        test_failed_step_stops_dependents(client)
    finally:
        client.force_close()

    print("All Blinder pipeline tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
