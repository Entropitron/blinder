#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the self-contained visual QA / lookdev HTML report.

Usage:
    python3 tests/blinder/report_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
from typing import Any


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))

from blinder_client import BlinderClient  # noqa: E402


MARKER = "BLINDER_REPORT_JSON:"
STARTER_SCENE = os.path.join(REPO_ROOT, "scripts", "blinder_agent_kit", "templates", "studio_prop.blinder.json")
WORKDIR_PREFIX = "blinder_qa_report_"


def _env() -> dict[str, str]:
    env = os.environ.copy()
    lib = "/opt/blinder-deps/lib"
    previous = env.get("LD_LIBRARY_PATH")
    env["LD_LIBRARY_PATH"] = lib if not previous else lib + os.pathsep + previous
    return env


def _run(blinder_bin: str, args: list[str], timeout: int = 600) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [blinder_bin, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=_env(),
    )


def _temp_workdirs() -> set[str]:
    root = tempfile.gettempdir()
    return {name for name in os.listdir(root) if name.startswith(WORKDIR_PREFIX)}


def _extract_json(stdout: str) -> dict[str, Any]:
    for line in reversed(stdout.splitlines()):
        stripped = line.strip()
        if not stripped.startswith("{") or not stripped.endswith("}"):
            continue
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and payload.get("command") == "report":
            return payload
    raise AssertionError(f"No report JSON object on stdout.\nSTDOUT:\n{stdout}")


def _extract_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER):])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def _assert_self_contained(html: str, *, require_diagnostics: bool, require_turntable: bool, require_scene_ir: bool) -> None:
    lowered = html.lower()
    assert lowered.startswith("<!doctype html>")
    assert "<script" not in lowered, "HTML contains an unescaped <script tag"
    assert "<link" not in lowered
    assert 'src="http' not in lowered and "src='http" not in lowered
    assert "data:image/png;base64," in html
    assert 'id="status"' in html and 'id="beauty"' in html and 'id="qa"' in html and 'id="spatial"' in html
    for view in ("front", "right", "back", "iso"):
        assert f"Beauty {view}" in html
    assert "Manifold" in html and "Watertight" in html and "Inverted normals" in html
    assert "QA findings" in html
    if require_diagnostics:
        assert 'id="diagnostics"' in html
        for mode in ("clay", "face_orientation", "uv_checker", "object_id"):
            assert mode in html
        assert "legend" in html or "swatch" in html
    if require_turntable:
        assert 'id="turntable"' in html and "Turntable" in html
    if require_scene_ir:
        assert "<details" in html and "schema_version" in html and ".blinder.json" in html


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "0"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=_env(),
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
        result = resp["result"]
        assert result.get("isError") is False, result["content"][0]["text"]
        return json.loads(result["content"][0]["text"])

    def close(self) -> int:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
        return int(self.proc.returncode or 0)

    def force_close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)


def test_python_api(blinder_bin: str) -> None:
    start = time.monotonic()
    tmp = tempfile.mkdtemp(prefix="blinder_report_py_")
    script_path = os.path.join(tmp, "script.py")
    source = r'''
import hashlib
import json
import os
import tempfile

import blinder

import blinder

XSS = "<script>alert(1)</script>"
AMP = '"&<>'

blinder.clear_scene()
base = blinder.create_cube("Base", size=1.0, location=(0.0, 0.0, 0.5))
top = blinder.create_cube("Top", size=0.4, location=(0.0, 0.0, 1.2))
mat = blinder.create_pbr_material("Paint", base_color=(0.2, 0.45, 0.8, 1.0), roughness=0.35)
blinder.assign_material([base, top], mat)
blinder.uv_smart_project(base)
blinder.uv_smart_project(top)
base.name = AMP
top.name = XSS
assert top.name == XSS, top.name
assert base.name == AMP, base.name

root = tempfile.gettempdir()
before = {name for name in os.listdir(root) if name.startswith("blinder_qa_report_")}
out = os.path.join(OUTDIR, "qa.html")
result = blinder.generate_qa_report(
    out,
    title="Lookdev <script>alert(1)</script>",
    qa_preset="game_realtime",
    resolution=(32, 32),
    samples=1,
    turntable_frames=3,
    include_turntable=True,
    include_diagnostics=True,
    include_scene_ir=True,
)
after = {name for name in os.listdir(root) if name.startswith("blinder_qa_report_")}
html = open(out, "r", encoding="utf-8").read()
digest = hashlib.sha256(html.encode("utf-8")).hexdigest()
payload = {
    "ok": True,
    "qa_passed": result["qa_passed"],
    "error_count": result["error_count"],
    "warning_count": result["warning_count"],
    "has_intersections": result["has_intersections"],
    "all_grounded": result["all_grounded"],
    "image_count": result["image_count"],
    "sections": result["sections"],
    "bytes": result["bytes"],
    "sha256": result["sha256"],
    "digest_matches": digest == result["sha256"] and result["bytes"] == os.path.getsize(out),
    "temp_clean": not (after - before),
    "uri_count": html.count("data:image/png;base64,"),
    "no_script": "<script" not in html.lower(),
    "escaped_script": "&lt;script&gt;alert(1)&lt;/script&gt;" in html,
    "escaped_amp": "&quot;&amp;&lt;&gt;" in html,
    "has_details": "<details" in html and "schema_version" in html,
    "has_beauty": all(label in html for label in ("Beauty front", "Beauty right", "Beauty back", "Beauty iso")),
    "has_diag": all(mode in html for mode in ("clay", "face_orientation", "uv_checker", "object_id")),
    "has_turntable": 'id="turntable"' in html,
    "has_qa": "QA findings" in html and "Manifold" in html,
    "has_spatial": 'id="spatial"' in html and "Intersections" in html,
    "names": [obj.name for obj in blinder.data.objects],
}
print("BLINDER_REPORT_JSON:" + json.dumps(payload))
'''
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(f"OUTDIR = {tmp!r}\n" + textwrap.dedent(source).lstrip("\n"))
        proc = _run(blinder_bin, ["--python", script_path], timeout=600)
        if proc.returncode != 0:
            raise AssertionError(
                f"python API script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        data = _extract_marker(proc.stdout)
        assert data["digest_matches"] is True
        assert data["temp_clean"] is True
        assert data["no_script"] is True
        assert data["escaped_script"] is True and data["escaped_amp"] is True
        assert data["uri_count"] == data["image_count"] >= 9
        assert data["sections"] == ["status", "beauty", "diagnostics", "turntable", "qa", "spatial", "scene_ir"]
        assert data["has_details"] and data["has_beauty"] and data["has_diag"] and data["has_turntable"]
        assert data["has_qa"] and data["has_spatial"]
        assert isinstance(data["qa_passed"], bool)
        assert set(data["names"]) == {'"&<>', "<script>alert(1)</script>"}
        print(
            f"[PASS] test_python_api ({time.monotonic() - start:.3f}s): "
            f"images={data['image_count']} bytes={data['bytes']} qa_passed={data['qa_passed']}"
        )
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def test_cli_help_and_report(blinder_bin: str) -> None:
    start = time.monotonic()
    help_proc = _run(blinder_bin, ["-c", "report", "--help"], timeout=120)
    assert help_proc.returncode == 0, f"report --help failed ({help_proc.returncode}):\n{help_proc.stderr}\n{help_proc.stdout}"
    for flag in (
        "--output",
        "--title",
        "--qa-preset",
        "--resolution",
        "--samples",
        "--turntable-frames",
        "--no-turntable",
        "--no-diagnostics",
        "--lighting",
        "--strict",
        "--json",
    ):
        assert flag in help_proc.stdout, f"report --help missing {flag}:\n{help_proc.stdout}"

    tmp = tempfile.mkdtemp(prefix="blinder_report_cli_")
    out = os.path.join(tmp, "report.html")
    before = _temp_workdirs()
    try:
        proc = _run(
            blinder_bin,
            [
                "-c",
                "report",
                STARTER_SCENE,
                "-o",
                out,
                "--resolution",
                "64x64",
                "--samples",
                "2",
                "--turntable-frames",
                "4",
                "--strict",
                "--json",
            ],
            timeout=900,
        )
        if proc.returncode != 0:
            extra = ""
            if os.path.isfile(out):
                extra = "\nHTML head:\n" + open(out, encoding="utf-8").read()[:1500]
            raise AssertionError(
                f"report CLI failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}{extra}"
            )
        payload = _extract_json(proc.stdout)
        assert payload["ok"] is True and payload["exit_code"] == 0 and payload["passed"] is True
        assert payload["command"] == "report" and payload["source_kind"] == "scene_ir"
        report = payload["report"]
        assert report["filepath"] == os.path.abspath(out)
        assert report["qa_passed"] is True and report["has_intersections"] is False and report["all_grounded"] is True
        html = open(out, "r", encoding="utf-8").read()
        _assert_self_contained(html, require_diagnostics=True, require_turntable=True, require_scene_ir=True)
        assert html.count("data:image/png;base64,") == report["image_count"] >= 9
        assert hashlib.sha256(html.encode("utf-8")).hexdigest() == report["sha256"]
        assert report["bytes"] == os.path.getsize(out)
        assert not (_temp_workdirs() - before)
        stdout_lines = [line for line in proc.stdout.splitlines() if line.strip()]
        assert len(stdout_lines) == 1, proc.stdout
        print(
            f"[PASS] test_cli_help_and_report ({time.monotonic() - start:.3f}s): "
            f"help exit 0, strict JSON images={report['image_count']} bytes={report['bytes']}"
        )
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def test_mcp_generate_report(blinder_bin: str) -> None:
    start = time.monotonic()
    tmp = tempfile.mkdtemp(prefix="blinder_report_mcp_")
    out = os.path.join(tmp, "nested", "mcp-report.html")
    client = McpClient(blinder_bin)
    before = _temp_workdirs()
    try:
        init = client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "report", "version": "1"}},
        )["result"]
        client.notify("notifications/initialized")
        assert "blinder_generate_report" in init["instructions"]
        tools = client.call("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in tools}
        assert "blinder_generate_report" in names
        assert len(names) == 41, sorted(names)
        schema = next(tool for tool in tools if tool["name"] == "blinder_generate_report")
        assert schema["inputSchema"]["additionalProperties"] is False
        assert schema["inputSchema"]["required"] == ["output_html"]

        client.tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Report",
                    "units": "meters",
                    "materials": {"McpMat": {"pbr": {"base_color": [0.75, 0.3, 0.2, 1.0], "roughness": 0.4}}},
                    "objects": [
                        {"name": "McpBase", "kind": "cube", "params": {"size": 1.0}, "location": [0.0, 0.0, 0.5], "material": "McpMat", "uv_project": "smart"},
                        {"name": "McpTop", "kind": "cube", "params": {"size": 0.3}, "location": [0.0, 0.0, 1.15], "material": "McpMat", "uv_project": "smart"},
                    ],
                },
            },
        )
        report = client.tool(
            "blinder_generate_report",
            {
                "output_html": out,
                "title": "MCP <b>Report</b>",
                "resolution": [32, 32],
                "samples": 1,
                "turntable_frames": 2,
                "qa_preset": "game_realtime",
                "include_diagnostics": True,
                "include_turntable": True,
                "include_scene_ir": True,
                "create_dirs": True,
            },
        )
        assert report["filepath"] == os.path.abspath(out)
        assert report["image_count"] >= 7
        assert "diagnostics" in report["sections"] and "turntable" in report["sections"] and "scene_ir" in report["sections"]
        html = open(out, "r", encoding="utf-8").read()
        _assert_self_contained(html, require_diagnostics=True, require_turntable=True, require_scene_ir=True)
        assert "&lt;b&gt;Report&lt;/b&gt;" in html
        assert "<b>" not in html
        assert "<script" not in html.lower()
        assert not (_temp_workdirs() - before)
        assert client.close() == 0
        print(
            f"[PASS] test_mcp_generate_report ({time.monotonic() - start:.3f}s): "
            f"41 tools, images={report['image_count']} bytes={report['bytes']}"
        )
    finally:
        client.force_close()
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def test_client_generate_qa_report(blinder_bin: str) -> None:
    start = time.monotonic()
    tmp = tempfile.mkdtemp(prefix="blinder_report_sdk_")
    out = os.path.join(tmp, "sdk.html")
    before = _temp_workdirs()
    try:
        with BlinderClient(blinder_bin, timeout=300, default_timeout=0, env=_env()) as client:
            client.compile_scene(
                {
                    "schema_version": "1.0",
                    "name": "Report",
                    "units": "meters",
                    "materials": {"SdkMat": {"pbr": {"base_color": [0.2, 0.55, 0.85, 1.0], "roughness": 0.3}}},
                    "objects": [
                        {
                            "name": "SdkBox",
                            "kind": "cube",
                            "params": {"size": 1.0},
                            "location": [0.0, 0.0, 0.5],
                            "material": "SdkMat",
                            "uv_project": "smart",
                        }
                    ],
                },
                clear=True,
                timeout_s=60,
            )
            report = client.generate_qa_report(
                out,
                title="SDK report",
                resolution=[32, 32],
                samples=1,
                include_turntable=False,
                include_diagnostics=False,
                include_scene_ir=True,
                qa_preset="game_realtime",
                timeout_s=0,
            )
        assert report["filepath"] == os.path.abspath(out)
        assert "diagnostics" not in report["sections"] and "turntable" not in report["sections"]
        assert "scene_ir" in report["sections"] and "beauty" in report["sections"]
        html = open(out, "r", encoding="utf-8").read()
        _assert_self_contained(html, require_diagnostics=False, require_turntable=False, require_scene_ir=True)
        assert 'id="diagnostics"' not in html and 'id="turntable"' not in html
        assert html.count("data:image/png;base64,") == report["image_count"] >= 4
        assert not (_temp_workdirs() - before)
        print(
            f"[PASS] test_client_generate_qa_report ({time.monotonic() - start:.3f}s): "
            f"images={report['image_count']} sections={report['sections']}"
        )
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder visual QA report tests.")
    parser.add_argument("blinder_bin", help="Path to the installed blinder executable.")
    args = parser.parse_args()
    test_python_api(args.blinder_bin)
    test_cli_help_and_report(args.blinder_bin)
    test_mcp_generate_report(args.blinder_bin)
    test_client_generate_qa_report(args.blinder_bin)
    print("All Blinder visual QA report tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
