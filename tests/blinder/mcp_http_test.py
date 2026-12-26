#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""End-to-end tests for Blinder MCP Streamable HTTP (`blinder -c mcp --transport http`).

Usage:
    python3 tests/blinder/mcp_http_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any


AUTH_TOKEN = "track-k-http-secret"
RPC_TIMEOUT_S = 180.0
READY_TIMEOUT_S = 120.0
EXPECTED_MIN_TOOL_COUNT = 242


class HttpMcpProcess:
    """Launch `blinder -c mcp --transport http` and discover the ephemeral port."""

    def __init__(self, blinder_bin: str, extra_args: list[str] | None = None) -> None:
        cmd = [
            blinder_bin,
            "-c",
            "mcp",
            "--transport",
            "http",
            "--port",
            "0",
            "--auth-token",
            AUTH_TOKEN,
            *(extra_args or []),
        ]
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._stdout_q: queue.Queue[str | None] = queue.Queue()
        self._stderr_lines: list[str] = []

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
        self.ready = self._wait_ready()
        self.base = f"http://127.0.0.1:{self.ready['port']}"
        self.mcp_url = self.ready["url"]
        self.session_id: str | None = None
        self._next_id = 0

    @property
    def stderr_text(self) -> str:
        return "".join(self._stderr_lines)

    def _wait_ready(self) -> dict[str, Any]:
        deadline = time.monotonic() + READY_TIMEOUT_S
        while time.monotonic() < deadline:
            remaining = max(0.1, deadline - time.monotonic())
            try:
                line = self._stdout_q.get(timeout=min(1.0, remaining))
            except queue.Empty:
                if self.proc.poll() is not None:
                    raise AssertionError(
                        f"HTTP MCP server exited before readiness ({self.proc.returncode}).\n"
                        f"STDERR:\n{self.stderr_text}"
                    )
                continue
            if line is None:
                raise AssertionError(
                    f"EOF waiting for HTTP readiness JSON.\nSTDERR:\n{self.stderr_text}"
                )
            stripped = line.strip()
            if not stripped:
                continue
            try:
                payload = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict) and payload.get("transport") == "http":
                return payload
        raise AssertionError(f"Timed out waiting for HTTP readiness JSON.\nSTDERR:\n{self.stderr_text}")

    def request(
        self,
        method: str,
        url: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = RPC_TIMEOUT_S,
    ) -> tuple[int, dict[str, str], bytes]:
        req = urllib.request.Request(url, data=body, method=method)
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_headers = {k.lower(): v for k, v in resp.headers.items()}
                return int(resp.status), raw_headers, resp.read()
        except urllib.error.HTTPError as exc:
            raw_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
            return int(exc.code), raw_headers, exc.read()

    def auth_headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {AUTH_TOKEN}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if extra:
            headers.update(extra)
        return headers

    def rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        notify: bool = False,
        extra_headers: dict[str, str] | None = None,
        timeout: float = RPC_TIMEOUT_S,
    ) -> tuple[int, dict[str, str], dict[str, Any] | None]:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        if not notify:
            self._next_id += 1
            payload["id"] = self._next_id
        status, headers, body = self.request(
            "POST",
            self.mcp_url,
            body=json.dumps(payload).encode("utf-8"),
            headers=self.auth_headers(extra_headers),
            timeout=timeout,
        )
        session = headers.get("mcp-session-id")
        if session:
            self.session_id = session
        parsed: dict[str, Any] | None
        if body:
            parsed = json.loads(body.decode("utf-8"))
        else:
            parsed = None
        return status, headers, parsed

    def terminate(self, timeout: float = 20.0) -> int:
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
        try:
            return self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            return self.proc.wait(timeout=10.0)

    def force_close(self) -> None:
        if self.proc.poll() is None:
            try:
                self.proc.send_signal(signal.SIGTERM)
                self.proc.wait(timeout=10.0)
            except Exception:
                self.proc.kill()
                self.proc.wait(timeout=10.0)


def _read_sse_messages(resp: Any, timeout: float = RPC_TIMEOUT_S) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    data_lines: list[str] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        raw = resp.readline()
        if not raw:
            break
        line = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
        if line in ("\n", "\r\n"):
            if data_lines:
                messages.append(json.loads("\n".join(data_lines)))
                data_lines = []
                last = messages[-1]
                if "id" in last and ("result" in last or "error" in last):
                    break
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip().rstrip("\r\n"))
    if data_lines:
        messages.append(json.loads("\n".join(data_lines)))
    return messages


def test_readiness_and_health(blinder_bin: str) -> None:
    start = time.monotonic()
    server = HttpMcpProcess(blinder_bin)
    try:
        ready = server.ready
        assert ready["transport"] == "http", ready
        assert ready["path"] == "/mcp", ready
        assert ready["auth_required"] is True, ready
        assert isinstance(ready["port"], int) and ready["port"] > 0, ready
        assert ready["url"] == f"http://127.0.0.1:{ready['port']}/mcp", ready
        status, _headers, body = server.request("GET", f"{server.base}/health")
        assert status == 200, (status, body)
        health = json.loads(body.decode("utf-8"))
        assert health["ok"] is True, health
        assert health["transport"] == "http", health
        assert "protocol_version" in health, health
        assert health["session_active"] is False, health
        print(f"[PASS] test_readiness_and_health ({time.monotonic() - start:.3f}s)")
    finally:
        server.force_close()


def test_auth_and_origin_guards(blinder_bin: str) -> None:
    start = time.monotonic()
    server = HttpMcpProcess(blinder_bin)
    try:
        init_body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "auth-test", "version": "1"},
                },
            }
        ).encode("utf-8")
        status, _headers, _body = server.request(
            "POST",
            server.mcp_url,
            body=init_body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        assert status == 401, status

        status, _headers, _body = server.request(
            "POST",
            server.mcp_url,
            body=init_body,
            headers={
                "Authorization": "Bearer wrong-token",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        assert status == 401, status

        status, _headers, _body = server.request(
            "POST",
            server.mcp_url,
            body=init_body,
            headers={
                "Authorization": f"Bearer {AUTH_TOKEN}",
                "Origin": "https://evil.example",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        assert status == 403, status
        print(f"[PASS] test_auth_and_origin_guards ({time.monotonic() - start:.3f}s)")
    finally:
        server.force_close()


def test_http_lifecycle_tools_and_session(blinder_bin: str) -> None:
    start = time.monotonic()
    server = HttpMcpProcess(blinder_bin)
    try:
        status, headers, init = server.rpc(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "http-lifecycle", "version": "1"},
            },
        )
        assert status == 200, (status, init)
        assert init is not None and "result" in init, init
        assert init["result"]["protocolVersion"] == "2025-06-18", init
        session_id = headers.get("mcp-session-id")
        assert session_id, headers
        assert server.session_id == session_id

        status, health_headers, health_body = server.request("GET", f"{server.base}/health")
        assert status == 200, status
        health = json.loads(health_body.decode("utf-8"))
        assert health["session_active"] is True, health
        del health_headers

        status, _headers, note = server.rpc("notifications/initialized", notify=True)
        assert status == 202, (status, note)
        assert note is None

        status, _headers, tools_resp = server.rpc("tools/list")
        assert status == 200, (status, tools_resp)
        assert tools_resp is not None and "result" in tools_resp, tools_resp
        tools = tools_resp["result"]["tools"]
        assert len(tools) >= EXPECTED_MIN_TOOL_COUNT, f"Expected at least {EXPECTED_MIN_TOOL_COUNT} tools, got {len(tools)}"
        tool_names = {tool["name"] for tool in tools}
        assert {"blinder_compile_scene", "blinder_scene_summary", "blinder_render_view"} <= tool_names, tool_names

        status, _headers, compiled = server.rpc(
            "tools/call",
            {
                "name": "blinder_compile_scene",
                "arguments": {
                    "clear": True,
                    "spec": {
                        "schema_version": "1.0",
                        "name": "HttpScene",
                        "units": "meters",
                        "objects": [{"name": "HeroCube", "kind": "cube", "params": {"size": 1.0}}],
                    },
                },
            },
        )
        assert status == 200, (status, compiled)
        assert compiled is not None and compiled["result"]["isError"] is False, compiled
        assert "structuredContent" in compiled["result"], compiled["result"].keys()
        assert isinstance(compiled["result"]["structuredContent"], dict)

        status, _headers, summary = server.rpc(
            "tools/call",
            {"name": "blinder_scene_summary", "arguments": {}},
        )
        assert status == 200, (status, summary)
        assert summary is not None and summary["result"]["isError"] is False, summary
        assert "structuredContent" in summary["result"], summary["result"].keys()
        structured = summary["result"]["structuredContent"]
        assert isinstance(structured, dict), structured
        assert structured.get("object_count", 0) >= 1, structured

        status, allow_headers, _body = server.request(
            "GET",
            server.mcp_url,
            headers=server.auth_headers(),
        )
        assert status == 405, status
        allow = allow_headers.get("allow", "")
        assert "POST" in allow and "DELETE" in allow, allow_headers

        status, _headers, body = server.request(
            "DELETE",
            server.mcp_url,
            headers=server.auth_headers(),
        )
        assert status == 204, (status, body)
        old_session = server.session_id
        server.session_id = old_session

        status, _headers, unknown = server.rpc("ping")
        assert status == 404, (status, unknown)

        status, _headers, missing = server.request(
            "DELETE",
            server.mcp_url,
            headers={
                "Authorization": f"Bearer {AUTH_TOKEN}",
                "Mcp-Session-Id": "definitely-not-a-session",
            },
        )
        assert status == 404, status
        print(f"[PASS] test_http_lifecycle_tools_and_session ({time.monotonic() - start:.3f}s)")
    finally:
        server.force_close()


def test_sse_progress_streaming(blinder_bin: str) -> None:
    start = time.monotonic()
    server = HttpMcpProcess(blinder_bin)
    try:
        status, _headers, init = server.rpc(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "sse-test", "version": "1"},
            },
        )
        assert status == 200 and init is not None and "result" in init, init
        status, _headers, _note = server.rpc("notifications/initialized", notify=True)
        assert status == 202, status

        payload = {
            "jsonrpc": "2.0",
            "id": "progress-http-1",
            "method": "tools/call",
            "params": {
                "name": "blinder_scene_summary",
                "arguments": {},
                "_meta": {"progressToken": "tok-http-summary"},
            },
        }
        req = urllib.request.Request(
            server.mcp_url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
        )
        req.add_header("Authorization", f"Bearer {AUTH_TOKEN}")
        req.add_header("Accept", "text/event-stream, application/json")
        req.add_header("Content-Type", "application/json")
        req.add_header("Mcp-Session-Id", server.session_id or "")
        with urllib.request.urlopen(req, timeout=RPC_TIMEOUT_S) as resp:
            assert int(resp.status) == 200, resp.status
            content_type = resp.headers.get("Content-Type", "")
            assert "text/event-stream" in content_type, content_type
            messages = _read_sse_messages(resp)
        progress = [msg for msg in messages if msg.get("method") == "notifications/progress"]
        results = [msg for msg in messages if msg.get("id") == "progress-http-1"]
        assert len(progress) >= 2, messages
        tokens = {msg["params"]["progressToken"] for msg in progress}
        assert tokens == {"tok-http-summary"}, progress
        assert progress[0]["params"]["progress"] == 0, progress
        assert progress[-1]["params"]["progress"] == 1, progress
        assert results, messages
        assert results[-1]["result"]["isError"] is False, results[-1]
        assert "structuredContent" in results[-1]["result"], results[-1]["result"].keys()
        print(f"[PASS] test_sse_progress_streaming ({time.monotonic() - start:.3f}s)")
    finally:
        server.force_close()


def test_options_cors_preflight(blinder_bin: str) -> None:
    start = time.monotonic()
    server = HttpMcpProcess(blinder_bin)
    try:
        status, headers, _body = server.request(
            "OPTIONS",
            server.mcp_url,
            headers={
                "Origin": "http://127.0.0.1:3000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization, content-type, mcp-session-id",
            },
        )
        assert status == 204, status
        assert headers.get("access-control-allow-origin") == "http://127.0.0.1:3000", headers
        allow_methods = headers.get("access-control-allow-methods", "")
        assert "POST" in allow_methods and "DELETE" in allow_methods, headers
        assert "authorization" in headers.get("access-control-allow-headers", "").lower(), headers

        status, _headers, _body = server.request(
            "OPTIONS",
            server.mcp_url,
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert status == 403, status

        status, _headers, _body = server.request(
            "POST",
            server.mcp_url,
            body=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "cors", "version": "1"},
                    },
                }
            ).encode("utf-8"),
            headers={
                "Origin": "http://127.0.0.1:3000",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        assert status == 401, status
        print(f"[PASS] test_options_cors_preflight ({time.monotonic() - start:.3f}s)")
    finally:
        server.force_close()


def test_non_loopback_requires_auth(blinder_bin: str) -> None:
    start = time.monotonic()
    env = os.environ.copy()
    env.pop("BLINDER_MCP_AUTH_TOKEN", None)
    proc = subprocess.run(
        [blinder_bin, "-c", "mcp", "--transport", "http", "--host", "0.0.0.0", "--port", "0"],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    assert proc.returncode != 0, (proc.returncode, proc.stdout, proc.stderr)
    combined = (proc.stdout or "") + (proc.stderr or "")
    assert "auth" in combined.lower() or "unauthenticated" in combined.lower() or "token" in combined.lower(), combined
    print(f"[PASS] test_non_loopback_requires_auth ({time.monotonic() - start:.3f}s)")


def test_queue_poll_while_job_runs(blinder_bin: str) -> None:
    start = time.monotonic()
    server = HttpMcpProcess(blinder_bin)
    try:
        status, _headers, init = server.rpc(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "queue-poll", "version": "1"},
            },
        )
        assert status == 200 and init is not None and "result" in init, init
        status, _headers, _note = server.rpc("notifications/initialized", notify=True)
        assert status == 202, status

        payload = {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {
                "name": "blinder_run_python",
                "arguments": {"code": "import time\ntime.sleep(2.0)\nresult = {'slept': True}"},
            },
        }
        holder: dict[str, Any] = {}

        def _slow_call() -> None:
            holder["result"] = server.request(
                "POST",
                server.mcp_url,
                body=json.dumps(payload).encode("utf-8"),
                headers=server.auth_headers(),
                timeout=RPC_TIMEOUT_S,
            )

        worker = threading.Thread(target=_slow_call, daemon=True)
        worker.start()

        saw_running = False
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            status, _headers, body = server.request(
                "GET",
                f"{server.base}/jobs",
                headers={"Authorization": f"Bearer {AUTH_TOKEN}"},
            )
            assert status == 200, (status, body)
            snapshot = json.loads(body.decode("utf-8"))
            current = snapshot.get("current") or {}
            counts = snapshot.get("counts") or {}
            if current.get("status") == "running" or counts.get("running", 0) >= 1:
                saw_running = True
                break
            if not worker.is_alive():
                break
            time.sleep(0.05)
        assert saw_running, f"did not observe a running job; last snapshot may have raced: {holder}"

        status, _headers, health_body = server.request("GET", f"{server.base}/health")
        assert status == 200, status
        health = json.loads(health_body.decode("utf-8"))
        assert health["ok"] is True, health

        status, _headers, poll = server.rpc("tools/call", {"name": "blinder_session_jobs", "arguments": {}})
        assert status == 200, (status, poll)
        assert poll is not None and poll["result"]["isError"] is False, poll
        poll_payload = poll["result"].get("structuredContent") or json.loads(poll["result"]["content"][0]["text"])
        assert poll_payload.get("ok") is True, poll_payload

        worker.join(timeout=RPC_TIMEOUT_S)
        assert not worker.is_alive(), "slow tools/call did not finish"
        call_status, _call_headers, call_body = holder["result"]
        assert call_status == 200, (call_status, call_body)
        finished = json.loads(call_body.decode("utf-8"))
        assert finished["result"]["isError"] is False, finished

        status, headers, async_body = server.request(
            "POST",
            server.mcp_url,
            body=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 100,
                    "method": "tools/call",
                    "params": {"name": "blinder_scene_summary", "arguments": {}},
                }
            ).encode("utf-8"),
            headers=server.auth_headers({"Blinder-Async": "1"}),
        )
        assert status == 202, (status, async_body)
        accepted = json.loads(async_body.decode("utf-8"))
        job_id = accepted["job_id"]
        assert headers.get("blinder-job-id") == job_id, headers
        done = None
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            status, _headers, body = server.request(
                "GET",
                f"{server.base}/jobs/{job_id}?include_result=1",
                headers={"Authorization": f"Bearer {AUTH_TOKEN}"},
            )
            assert status == 200, (status, body)
            done = json.loads(body.decode("utf-8"))
            job = done.get("job") or {}
            if job.get("status") in ("done", "failed"):
                break
            time.sleep(0.05)
        assert done is not None and done["job"]["status"] == "done", done
        print(f"[PASS] test_queue_poll_while_job_runs ({time.monotonic() - start:.3f}s)")
    finally:
        server.force_close()


def test_sigterm_clean_shutdown(blinder_bin: str) -> None:
    start = time.monotonic()
    server = HttpMcpProcess(blinder_bin)
    code = server.terminate(timeout=20.0)
    assert code == 0, f"SIGTERM exit {code}.\nSTDERR:\n{server.stderr_text}"
    print(f"[PASS] test_sigterm_clean_shutdown ({time.monotonic() - start:.3f}s)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder MCP Streamable HTTP tests.")
    parser.add_argument("blinder_bin", help="Path to installed Blinder executable")
    args = parser.parse_args()

    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: Blinder binary not found: {args.blinder_bin}", file=sys.stderr)
        return 2

    tests = [
        test_readiness_and_health,
        test_auth_and_origin_guards,
        test_http_lifecycle_tools_and_session,
        test_sse_progress_streaming,
        test_queue_poll_while_job_runs,
        test_options_cors_preflight,
        test_non_loopback_requires_auth,
        test_sigterm_clean_shutdown,
    ]
    for fn in tests:
        fn(args.blinder_bin)

    print("All Blinder MCP HTTP tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
