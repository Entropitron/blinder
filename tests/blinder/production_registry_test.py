#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Production registry modularization checks.

Usage:
    python3 tests/blinder/production_registry_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from typing import Any


MARKER = "BLINDER_PRODUCTION_REGISTRY_JSON:"
RPC_TIMEOUT_S = 180.0


class StdioJsonRpcClient:
    """Minimal newline-delimited JSON-RPC 2.0 client for `blinder -c mcp`."""

    def __init__(self, blinder_bin: str, extra_args: list[str] | None = None) -> None:
        cmd = [blinder_bin, "-c", "mcp", *(extra_args or [])]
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

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = RPC_TIMEOUT_S,
    ) -> dict[str, Any]:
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

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, f"Expected tool result for {name}, got: {resp}"
        return resp["result"]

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


def _tool_json(result: dict[str, Any]) -> dict[str, Any]:
    return json.loads(result["content"][0]["text"])


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 180) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_production_registry_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(source).lstrip("\n"))
        proc = subprocess.run(
            [blinder_bin, "--python", script_path],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


_REGISTRY_SCRIPT = r'''
import importlib
import json
import pkgutil
import time

from blinder import production
from blinder.ops_registry import DOMAIN_MODULES, TOOL_ORDER
from blinder.scene_ir_schema import SceneIRSchemaError, validate_instance

MARKER = "BLINDER_PRODUCTION_REGISTRY_JSON:"

started = time.perf_counter()
importlib.reload  # keep import machinery warm; registry already imported above
import_s = time.perf_counter() - started

names = list(production.TOOLS)
assert names, "production.TOOLS is empty"
assert len(names) == len(set(names)), "Duplicate tool names in production.TOOLS"
assert names == list(TOOL_ORDER), "production.TOOLS order drifted from TOOL_ORDER"
assert len(production.TOOLS) == 203, f"Expected 203 production tools, got {len(production.TOOLS)}"

for name, operation in production.TOOLS.items():
    assert isinstance(name, str) and name, name
    schema = {
        "type": "object",
        "properties": operation.properties,
        "additionalProperties": False,
        "required": list(operation.required),
    }
    assert schema["type"] == "object"
    assert isinstance(operation.properties, dict)
    assert isinstance(operation.required, tuple)
    for required_name in operation.required:
        assert required_name in operation.properties, f"{name} required {required_name} missing from properties"
    try:
        validate_instance({}, schema)
    except SceneIRSchemaError:
        pass
    except Exception as exc:
        raise AssertionError(f"{name} schema is not valid: {exc}") from exc
    assert name in production.TOOLS
    assert operation.method in production.METHODS
    assert production.METHODS[operation.method] is operation
    assert callable(operation.invoke)
    module_name, function_name = operation.method.split(".")
    assert module_name and function_name, operation.method

assert callable(production.handle)
assert callable(production._error)
assert production.METHODS is not None
assert production._METHODS is production.METHODS or production._METHODS == production.METHODS

# Domain submodules load cleanly and do not double-register tools.
loaded = []
seen = {}
package = importlib.import_module("blinder.ops_registry")
for info in pkgutil.iter_modules(package.__path__):
    module = importlib.import_module(f"blinder.ops_registry.{info.name}")
    loaded.append(info.name)
    tools = getattr(module, "TOOLS", None)
    if not tools:
        continue
    for tool_name in tools:
        assert tool_name not in seen, f"{tool_name} registered in {seen[tool_name]} and {info.name}"
        seen[tool_name] = info.name
assert set(seen) == set(production.TOOLS), (set(production.TOOLS) ^ set(seen))
assert "core" in loaded
assert "qa_diff" in loaded
for module in DOMAIN_MODULES:
    assert module.__name__.startswith("blinder.ops_registry")

# Error envelope keeps code/message/details and adds optional hint/retryable.
plain = production._error("INVALID_PARAM", "name is required", {"field": "name"})
assert plain["ok"] is False
assert plain["error"]["code"] == "INVALID_PARAM"
assert plain["error"]["message"] == "name is required"
assert plain["error"]["details"] == {"field": "name"}
assert "hint" not in plain["error"]
assert "retryable" not in plain["error"]

hinted = production._error(
    "INVALID_PARAM",
    "filepath is required",
    {"field": "filepath"},
    hint="Pass filepath as a non-empty string.",
    retryable=False,
)
assert hinted["error"]["code"] == "INVALID_PARAM"
assert hinted["error"]["message"] == "filepath is required"
assert hinted["error"]["details"] == {"field": "filepath"}
assert hinted["error"]["hint"] == "Pass filepath as a non-empty string."
assert hinted["error"]["retryable"] is False

timeout = production._error("TIMEOUT", "provider timed out", {"job_id": "abc"})
assert timeout["error"]["code"] == "TIMEOUT"
assert timeout["error"]["message"] == "provider timed out"
assert timeout["error"]["details"] == {"job_id": "abc"}
assert timeout["error"]["retryable"] is True

busy = production._error("BUSY", "GPU lease is held", retryable=True, hint="Retry after the running job finishes.")
assert busy["error"]["retryable"] is True
assert busy["error"]["hint"].startswith("Retry")

missing = production.handle("blinder_not_a_tool", {})
assert missing["ok"] is False
assert missing["error"]["code"] == "METHOD_NOT_FOUND"
assert "code" in missing["error"] and "message" in missing["error"] and "details" in missing["error"]

print(MARKER + json.dumps({
    "ok": True,
    "tools": len(production.TOOLS),
    "domains": loaded,
    "import_s": import_s,
}))
'''


def test_registry_contracts(blinder_bin: str) -> None:
    start = time.monotonic()
    report = launch_script(blinder_bin, _REGISTRY_SCRIPT)
    assert report["ok"] is True
    assert report["tools"] == 203
    print(
        f"[PASS] test_registry_contracts ({time.monotonic() - start:.3f}s): "
        f"{report['tools']} tools, domains={report['domains']}"
    )


def test_mcp_spot_checks(blinder_bin: str) -> None:
    start = time.monotonic()
    client = StdioJsonRpcClient(blinder_bin)
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "blinder-production-registry", "version": "1.0"},
            },
        )
        assert "result" in init, init
        client.notify("notifications/initialized")
        tools = client.call("tools/list")["result"]["tools"]
        names = [tool["name"] for tool in tools]
        assert len(tools) == 265, f"Expected 265 MCP tools, got {len(tools)}"
        assert len(names) == len(set(names)), "Duplicate MCP tool names"

        providers = _tool_json(client.call_tool("blinder_providers"))
        assert isinstance(providers, dict), providers
        doctor = _tool_json(client.call_tool("blinder_provider_doctor"))
        assert isinstance(doctor, dict), doctor
        assert doctor.get("ok") is True, doctor
        assert "gpu_lease" in doctor and "providers" in doctor, doctor

        assembly = client.call_tool("blinder_assembly_check")
        assert assembly.get("isError") in (False, True), assembly
        assembly_payload = _tool_json(assembly)
        assert isinstance(assembly_payload, dict), assembly_payload

        inspect = client.call_tool("blinder_solid_inspect")
        inspect_payload = _tool_json(inspect)
        assert isinstance(inspect_payload, dict), inspect_payload

        listed = client.call_tool("blinder_list_controls", {"owner": "missing_armature"})
        listed_payload = _tool_json(listed)
        assert isinstance(listed_payload, dict), listed_payload

        sweep = client.call_tool("blinder_sweep", {"action": {"status": {"sweep": "/tmp/missing-sweep"}}})
        sweep_payload = _tool_json(sweep)
        assert isinstance(sweep_payload, dict), sweep_payload

        print(
            f"[PASS] test_mcp_spot_checks ({time.monotonic() - start:.3f}s): "
            "providers, assembly_check, solid_inspect, list_controls, sweep"
        )
    finally:
        client.force_close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run production registry modularization tests.")
    parser.add_argument("blinder_bin", help="Path to installed Blinder executable")
    args = parser.parse_args()

    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: Blinder binary not found: {args.blinder_bin}", file=sys.stderr)
        return 2

    test_registry_contracts(args.blinder_bin)
    test_mcp_spot_checks(args.blinder_bin)
    print("All production registry tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
