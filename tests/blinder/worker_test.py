#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""End-to-end tests for the persistent ``blinder -c serve`` JSON-RPC worker.

Usage:
    python3 tests/blinder/worker_test.py /path/to/blinder

The suite talks to a real ``blinder`` subprocess over stdio and a Unix socket.
It has no third-party dependencies.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import signal
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from typing import Any


PROTOCOL_VERSION = "1.0"
BASELINE_CHECKPOINT = "__blinder_initial__"

# JSON-RPC / Blinder error codes from blinder.protocol.
ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_EXECUTION = -32000
ERR_TIMEOUT = -32001
ERR_BUDGET_EXCEEDED = -32002
ERR_OPERATOR = -32004

STARTUP_TIMEOUT_S = 180.0
RPC_TIMEOUT_S = 60.0

BUILD_OPTION_KEYS = (
    "headless",
    "blinder_agent",
    "cycles",
    "io_wavefront_obj",
    "io_stl",
    "io_ply",
    "io_fbx",
    "usd",
)


def _dump(value: Any) -> str:
    try:
        return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, default=str)
    except TypeError:
        return repr(value)


def _tail(text: str, limit: int = 4000) -> str:
    if len(text) <= limit:
        return text
    return f"...({len(text) - limit} chars truncated)...\n" + text[-limit:]


class _PipePump:
    """Background reader so a full pipe cannot deadlock the worker."""

    def __init__(self, stream: Any, line_queue: queue.Queue[str | None] | None = None) -> None:
        self.lines: list[str] = []
        self.error: BaseException | None = None
        self._queue = line_queue
        self._thread = threading.Thread(target=self._run, args=(stream,), daemon=True)
        self._thread.start()

    def _run(self, stream: Any) -> None:
        try:
            for line in stream:
                self.lines.append(line)
                if self._queue is not None:
                    self._queue.put(line)
        except BaseException as exc:  # noqa: BLE001 - surfaced to the test thread
            self.error = exc
            self.lines.append(f"<pipe read failed: {exc!r}>\n")
        finally:
            if self._queue is not None:
                self._queue.put(None)

    def join(self, timeout: float = 5.0) -> None:
        self._thread.join(timeout=timeout)

    def text(self) -> str:
        return "".join(self.lines)


def _check_envelope(payload: Any, *, what: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise AssertionError(f"{what}: expected a JSON object, got {type(payload).__name__}: {payload!r}")
    if payload.get("jsonrpc") != "2.0":
        raise AssertionError(f"{what}: jsonrpc must be '2.0', got:\n{_dump(payload)}")
    if "id" not in payload:
        raise AssertionError(f"{what}: response is missing 'id':\n{_dump(payload)}")
    has_result = "result" in payload
    has_error = "error" in payload
    if has_result == has_error:
        raise AssertionError(f"{what}: expected exactly one of 'result' or 'error':\n{_dump(payload)}")
    return payload


def _object_names(summary: dict[str, Any]) -> list[str]:
    objects = summary.get("objects")
    if not isinstance(objects, list):
        raise AssertionError(f"scene.summary.objects is not a list:\n{_dump(summary)}")
    names: list[str] = []
    for entry in objects:
        if not isinstance(entry, dict) or "name" not in entry:
            raise AssertionError(f"scene object entry is missing 'name':\n{_dump(summary)}")
        names.append(entry["name"])
    return names


def _create_object_code(name: str) -> str:
    mesh_name = f"{name}Mesh"
    return (
        "import bpy\n"
        f"mesh = bpy.data.meshes.new({mesh_name!r})\n"
        f"obj = bpy.data.objects.new({name!r}, mesh)\n"
        "bpy.context.scene.collection.objects.link(obj)\n"
    )


class WorkerSession:
    """Stdio JSON-RPC client for one ``blinder -c serve`` process."""

    def __init__(self, blinder_bin: str, extra_args: list[str] | None = None) -> None:
        self.blinder_bin = blinder_bin
        self.extra_args = list(extra_args or [])
        self.command = [blinder_bin, "-c", "serve", *self.extra_args]
        self.proc = subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            start_new_session=True,
        )
        self._out_q: queue.Queue[str | None] = queue.Queue()
        assert self.proc.stdout is not None and self.proc.stderr is not None
        self._stdout_pump = _PipePump(self.proc.stdout, self._out_q)
        self._stderr_pump = _PipePump(self.proc.stderr)
        self._next_id = 1
        self._closed = False
        self._stdout_eof = False
        self.responses_read = 0

    def __enter__(self) -> WorkerSession:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        self.close()
        return False

    def _diagnostics(self) -> str:
        rc = self.proc.poll()
        return (
            f"command: {self.command!r}\n"
            f"pid: {self.proc.pid} returncode: {rc}\n"
            f"--- stdout ({len(self._stdout_pump.lines)} lines) ---\n"
            f"{_tail(self._stdout_pump.text())}\n"
            f"--- stderr ---\n"
            f"{_tail(self._stderr_pump.text())}"
        )

    def _write(self, line: str) -> None:
        if self.proc.poll() is not None:
            raise AssertionError(
                f"worker exited before the request could be sent (code {self.proc.returncode}).\n"
                f"{self._diagnostics()}"
            )
        if self.proc.stdin is None:
            raise AssertionError(f"worker stdin is closed.\n{self._diagnostics()}")
        try:
            self.proc.stdin.write(line)
            self.proc.stdin.flush()
        except BrokenPipeError as exc:
            raise AssertionError(f"worker stdin pipe broke.\n{self._diagnostics()}") from exc

    def read_response(self, timeout: float, *, what: str) -> dict[str, Any]:
        if self._stdout_eof:
            raise AssertionError(f"{what}: stdout already reached EOF.\n{self._diagnostics()}")
        try:
            line = self._out_q.get(timeout=timeout)
        except queue.Empty as exc:
            raise AssertionError(
                f"{what}: timed out after {timeout:.1f}s waiting for a JSON-RPC response.\n"
                f"{self._diagnostics()}"
            ) from exc
        if line is None:
            self._stdout_eof = True
            detail = f"stdout pump error: {self._stdout_pump.error!r}" if self._stdout_pump.error else ""
            raise AssertionError(f"{what}: worker stdout closed before a response.\n{detail}\n{self._diagnostics()}")
        self.responses_read += 1
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AssertionError(
                f"{what}: response line is not JSON ({exc}): {line!r}\n{self._diagnostics()}"
            ) from exc
        return _check_envelope(payload, what=what)

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        req_id: int | str | None = None,
        timeout: float = RPC_TIMEOUT_S,
        notification: bool = False,
    ) -> dict[str, Any] | None:
        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notification:
            if req_id is None:
                req_id = self._next_id
                self._next_id += 1
            body["id"] = req_id
        self._write(json.dumps(body, separators=(",", ":"), ensure_ascii=False) + "\n")
        if notification:
            return None
        # The first call also covers Blender process startup.
        effective = timeout if self.responses_read else max(timeout, STARTUP_TIMEOUT_S)
        return self.read_response(effective, what=f"{method} id={req_id}")

    def send_raw(self, raw: str, *, timeout: float = RPC_TIMEOUT_S, what: str = "raw request") -> dict[str, Any]:
        if not raw.endswith("\n"):
            raw += "\n"
        self._write(raw)
        effective = timeout if self.responses_read else max(timeout, STARTUP_TIMEOUT_S)
        return self.read_response(effective, what=what)

    def ok(self, response: dict[str, Any] | None, *, what: str) -> dict[str, Any]:
        if response is None:
            raise AssertionError(f"{what}: notification produced no response object to check")
        if "error" in response:
            raise AssertionError(f"{what}: expected a result, got error:\n{_dump(response)}\n{self._diagnostics()}")
        result = response["result"]
        if not isinstance(result, dict):
            raise AssertionError(f"{what}: expected a result object, got {result!r}\n{self._diagnostics()}")
        return result

    def error(self, response: dict[str, Any] | None, code: int, *, what: str) -> dict[str, Any]:
        if response is None:
            raise AssertionError(f"{what}: missing response")
        if "error" not in response:
            raise AssertionError(
                f"{what}: expected error code {code}, got a result:\n{_dump(response)}\n{self._diagnostics()}"
            )
        err = response["error"]
        if not isinstance(err, dict):
            raise AssertionError(f"{what}: error member is not an object:\n{_dump(response)}")
        if err.get("code") != code:
            raise AssertionError(
                f"{what}: expected error code {code}, got {err.get('code')!r}.\n"
                f"full response:\n{_dump(response)}\n{self._diagnostics()}"
            )
        if not isinstance(err.get("message"), str) or not err["message"]:
            raise AssertionError(f"{what}: error message is empty:\n{_dump(response)}")
        return err

    def assert_protocol_stdout_clean(self) -> None:
        """Every stdout line must be one JSON-RPC response, with no fd-1 leakage."""
        if self._stdout_pump.error is not None:
            raise AssertionError(f"stdout reader failed: {self._stdout_pump.error!r}\n{self._diagnostics()}")
        text = self._stdout_pump.text()
        problems: list[str] = []
        if "RAW_FD1_NOISE" in text:
            problems.append("stdout contains RAW_FD1_NOISE (OS fd 1 was not isolated from the protocol stream)")
        if "Blender quit" in text:
            problems.append("stdout contains 'Blender quit'")
        if len(self._stdout_pump.lines) != self.responses_read:
            problems.append(
                f"stdout line count {len(self._stdout_pump.lines)} != responses consumed {self.responses_read}"
            )
        for idx, line in enumerate(self._stdout_pump.lines, start=1):
            stripped = line.strip()
            if not stripped:
                problems.append(f"line {idx} is blank: {line!r}")
                continue
            try:
                payload = json.loads(stripped)
            except json.JSONDecodeError as exc:
                problems.append(f"line {idx} is not JSON ({exc}): {stripped[:400]!r}")
                continue
            if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
                problems.append(f"line {idx} is not a JSON-RPC 2.0 object: {stripped[:400]!r}")
                continue
            if "id" not in payload or (("result" in payload) == ("error" in payload)):
                problems.append(f"line {idx} is not a single result/error response: {stripped[:400]!r}")
        if problems:
            raise AssertionError(
                "worker stdout is not an exclusive JSON-RPC stream:\n- "
                + "\n- ".join(problems)
                + "\n"
                + self._diagnostics()
            )

    def close(self, *, shutdown: bool = True, timeout: float = 20.0) -> int | None:
        if self._closed:
            return self.proc.poll()
        self._closed = True
        try:
            if shutdown and self.proc.poll() is None and not self._stdout_eof:
                try:
                    self.request("shutdown", req_id=900001, timeout=timeout)
                except Exception:
                    pass
            if self.proc.stdin is not None and not self.proc.stdin.closed:
                try:
                    self.proc.stdin.close()
                except OSError:
                    pass
            try:
                self.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self._signal_group(signal.SIGTERM)
                try:
                    self.proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    self._signal_group(signal.SIGKILL)
                    try:
                        self.proc.wait(timeout=5.0)
                    except subprocess.TimeoutExpired:
                        pass
        finally:
            self._stdout_pump.join()
            self._stderr_pump.join()
        return self.proc.poll()

    def _signal_group(self, sig: int) -> None:
        try:
            os.killpg(self.proc.pid, sig)
        except ProcessLookupError:
            pass


class UnixClient:
    """One connection to a ``--transport unix`` worker."""

    def __init__(self, path: str) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(path)
        self.reader = self.sock.makefile("r", encoding="utf-8", newline="\n")
        self.writer = self.sock.makefile("w", encoding="utf-8", newline="\n", buffering=1)
        self._next_id = 1
        self._closed = False

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        req_id: int | None = None,
        timeout: float = RPC_TIMEOUT_S,
    ) -> dict[str, Any]:
        if req_id is None:
            req_id = self._next_id
            self._next_id += 1
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            body["params"] = params
        self.writer.write(json.dumps(body, separators=(",", ":"), ensure_ascii=False) + "\n")
        self.writer.flush()
        self.sock.settimeout(timeout)
        try:
            line = self.reader.readline()
        except TimeoutError as exc:
            raise AssertionError(f"{method} id={req_id}: timed out after {timeout:.1f}s on the unix socket") from exc
        if not line:
            raise AssertionError(f"{method} id={req_id}: unix socket closed without a response")
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AssertionError(f"{method} id={req_id}: response is not JSON ({exc}): {line!r}") from exc
        return _check_envelope(payload, what=f"{method} id={req_id}")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for stream in (self.writer, self.reader):
            try:
                stream.close()
            except OSError:
                pass
        try:
            self.sock.close()
        except OSError:
            pass


def _find_report(reports: Any, *, report_type: str, message: str, source: str, what: str) -> dict[str, Any]:
    if not isinstance(reports, list):
        raise AssertionError(f"{what}: reports is not a list: {reports!r}")
    matches = [
        item
        for item in reports
        if isinstance(item, dict) and item.get("type") == report_type and item.get("message") == message
    ]
    if not matches:
        raise AssertionError(
            f"{what}: no report with type={report_type!r} message={message!r}.\nreports:\n{_dump(reports)}"
        )
    found = matches[0]
    if found.get("source") != source:
        raise AssertionError(
            f"{what}: report source is {found.get('source')!r}, expected {source!r}.\nreport:\n{_dump(found)}"
        )
    if not isinstance(found.get("session_uid"), int):
        raise AssertionError(f"{what}: report session_uid is not an int:\n{_dump(found)}")
    return found


def _kill_process_group(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            pass


def test_serve_help(blinder_bin: str) -> None:
    started = time.monotonic()
    proc = subprocess.run(
        [blinder_bin, "-c", "serve", "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=STARTUP_TIMEOUT_S,
        check=False,
    )
    combined = f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    if proc.returncode != 0:
        raise AssertionError(f"blinder -c serve --help exited {proc.returncode}, expected 0.\n{combined}")
    if "usage:" not in proc.stdout.lower():
        raise AssertionError(f"--help did not print usage text.\n{combined}")
    if "JSON-RPC" not in proc.stdout and "json-rpc" not in proc.stdout.lower():
        raise AssertionError(f"--help usage text does not describe the JSON-RPC worker.\n{combined}")
    if "--socket" not in proc.stdout:
        raise AssertionError(f"--help is missing the --socket option.\n{combined}")
    _pass("serve_help", started, "usage text on stdout, exit 0")


def test_stdio_basic_and_fd_isolation(blinder_bin: str) -> None:
    started = time.monotonic()
    with WorkerSession(blinder_bin) as session:
        ping = session.ok(session.request("ping", req_id=1), what="ping")
        if ping.get("pong") is not True:
            raise AssertionError(f"ping result pong is not true:\n{_dump(ping)}\n{session._diagnostics()}")

        info = session.ok(session.request("info", req_id=2), what="info")
        if info.get("protocol_version") != PROTOCOL_VERSION:
            raise AssertionError(
                f"info.protocol_version is {info.get('protocol_version')!r}, expected {PROTOCOL_VERSION!r}.\n"
                f"{_dump(info)}"
            )
        build_options = info.get("build_options")
        if not isinstance(build_options, dict):
            raise AssertionError(f"info.build_options is not an object:\n{_dump(info)}")
        missing = [key for key in BUILD_OPTION_KEYS if key not in build_options]
        if missing:
            raise AssertionError(f"info.build_options missing {missing}:\n{_dump(build_options)}")
        rss = info.get("memory_rss_mb")
        if isinstance(rss, bool) or not isinstance(rss, (int, float)) or rss < 0:
            raise AssertionError(f"info.memory_rss_mb must be a non-negative number, got {rss!r}")

        summary = session.ok(session.request("scene.summary", req_id=3), what="scene.summary")
        if summary.get("object_count") != 0 or _object_names(summary) != []:
            raise AssertionError(f"expected an empty startup scene, got:\n{_dump(summary)}")

        noise_code = "import os\nos.write(1, b'RAW_FD1_NOISE\\n')\nprint('PY_STDOUT_OK')\n"
        exec_result = session.ok(
            session.request("exec", {"code": noise_code}, req_id=4),
            what="exec fd isolation",
        )
        stdout = exec_result.get("stdout")
        if not isinstance(stdout, str) or "PY_STDOUT_OK\n" not in stdout:
            raise AssertionError(
                f"exec result stdout should contain 'PY_STDOUT_OK\\n', got {stdout!r}.\n{_dump(exec_result)}"
            )
        if "RAW_FD1_NOISE" in stdout:
            raise AssertionError(f"Python-captured stdout includes OS fd 1 noise:\n{_dump(exec_result)}")

        session.close(shutdown=True)
        session.assert_protocol_stdout_clean()
        stderr = session._stderr_pump.text()
        if "RAW_FD1_NOISE" not in stderr:
            raise AssertionError(
                "stderr does not contain RAW_FD1_NOISE after os.write(1, ...).\n" + session._diagnostics()
            )

    _pass(
        "stdio_basic_and_fd_isolation",
        started,
        "ping/info/empty scene; fd 1 noise on stderr; Python stdout captured; protocol stream is JSON-only",
    )


def test_protocol_errors_and_notifications(blinder_bin: str) -> None:
    started = time.monotonic()
    with WorkerSession(blinder_bin) as session:
        parse_resp = session.send_raw("{not-json\n", what="malformed JSON")
        parse_err = session.error(parse_resp, ERR_PARSE, what="malformed JSON")
        if parse_resp.get("id") is not None:
            raise AssertionError(f"parse error id should be null, got {parse_resp.get('id')!r}:\n{_dump(parse_resp)}")
        if "Parse error" not in parse_err["message"]:
            raise AssertionError(f"parse error message should mention 'Parse error':\n{_dump(parse_resp)}")

        invalid_resp = session.send_raw(
            '{"id": 21, "method": "ping"}\n',
            what="invalid JSON-RPC envelope",
        )
        session.error(invalid_resp, ERR_INVALID_REQUEST, what="invalid JSON-RPC envelope")
        if invalid_resp.get("id") != 21:
            raise AssertionError(f"invalid-request error id should be 21:\n{_dump(invalid_resp)}")

        unknown = session.request("no.such.method", req_id=22)
        unknown_err = session.error(unknown, ERR_METHOD_NOT_FOUND, what="unknown method")
        if unknown is None or unknown.get("id") != 22:
            raise AssertionError(f"unknown-method error id should be 22:\n{_dump(unknown)}")
        if "no.such.method" not in unknown_err["message"]:
            raise AssertionError(f"unknown-method message should name the method:\n{_dump(unknown)}")

        invalid_params = session.send_raw(
            '{"jsonrpc":"2.0","id":23,"method":"ping","params":[1,2]}\n',
            what="invalid params",
        )
        session.error(invalid_params, ERR_INVALID_PARAMS, what="invalid params")
        if invalid_params.get("id") != 23:
            raise AssertionError(f"invalid-params error id should be 23:\n{_dump(invalid_params)}")

        # A notification has no "id" and must not produce a response line.
        session.request("ping", notification=True)
        follow = session.request("ping", req_id=99)
        if follow is None or follow.get("id") != 99:
            raise AssertionError(
                "notification was not silent: the next response was not ping id 99.\n"
                f"response:\n{_dump(follow)}\n{session._diagnostics()}"
            )
        pong = session.ok(follow, what="ping after notification")
        if pong.get("pong") is not True:
            raise AssertionError(f"ping id 99 did not pong:\n{_dump(follow)}")

        session.close(shutdown=True)
        session.assert_protocol_stdout_clean()

    _pass(
        "protocol_errors_and_notifications",
        started,
        "codes -32700/-32600/-32601/-32602; notification produced no response before id 99",
    )


_REPORT_OPERATORS = textwrap.dedent(
    """\
    import bpy

    class BLINDER_OT_report_demo(bpy.types.Operator):
        bl_idname = "blinder.report_demo"
        bl_label = "Blinder Report Demo"

        def execute(self, context):
            self.report({"INFO"}, "hello info")
            self.report({"WARNING"}, "hello warn")
            return {"FINISHED"}

    class BLINDER_OT_report_fail(bpy.types.Operator):
        bl_idname = "blinder.report_fail"
        bl_label = "Blinder Report Fail"

        def execute(self, context):
            self.report({"ERROR"}, "hello error")
            return {"CANCELLED"}

    bpy.utils.register_class(BLINDER_OT_report_demo)
    bpy.utils.register_class(BLINDER_OT_report_fail)
    """
)


def test_structured_report_capture(blinder_bin: str) -> None:
    started = time.monotonic()
    with WorkerSession(blinder_bin) as session:
        registered = session.ok(
            session.request("exec", {"code": _REPORT_OPERATORS}),
            what="exec register report operators",
        )
        if registered.get("reports") not in ([], None) and any(
            isinstance(item, dict) and item.get("message") in {"hello info", "hello warn", "hello error"}
            for item in registered.get("reports", [])
        ):
            raise AssertionError(f"registration exec unexpectedly emitted hello reports:\n{_dump(registered)}")

        called = session.ok(
            session.request("op.call", {"operator": "blinder.report_demo"}),
            what="op.call blinder.report_demo",
        )
        status = called.get("status")
        if status != ["FINISHED"]:
            raise AssertionError(f"op.call status should be ['FINISHED'], got {status!r}.\n{_dump(called)}")
        reports = called.get("reports")
        _find_report(
            reports,
            report_type="INFO",
            message="hello info",
            source="BLINDER_OT_report_demo",
            what="op.call INFO",
        )
        _find_report(
            reports,
            report_type="WARNING",
            message="hello warn",
            source="BLINDER_OT_report_demo",
            what="op.call WARNING",
        )

        ping = session.ok(session.request("ping", req_id=50), what="ping after reports")
        if "reports" in ping:
            raise AssertionError(f"ping re-emitted reports:\n{_dump(ping)}")
        follow = session.ok(
            session.request("exec", {"code": "result = 'clean'\n"}),
            what="exec after report drain",
        )
        leaked = [
            item
            for item in follow.get("reports", [])
            if isinstance(item, dict) and item.get("message") in {"hello info", "hello warn", "hello error"}
        ]
        if leaked or follow.get("reports") not in ([],):
            raise AssertionError(
                "reports were not drained; a later exec still observed operator reports.\n"
                f"exec result:\n{_dump(follow)}"
            )

        failed = session.request("op.call", {"operator": "blinder.report_fail"})
        err = session.error(failed, ERR_OPERATOR, what="op.call ERROR+CANCELLED")
        data = err.get("data")
        if not isinstance(data, dict):
            raise AssertionError(f"operator error is missing structured data:\n{_dump(failed)}")
        _find_report(
            data.get("reports"),
            report_type="ERROR",
            message="hello error",
            source="BLINDER_OT_report_fail",
            what="op.call error reports",
        )

        session.close(shutdown=True)
        session.assert_protocol_stdout_clean()

    _pass(
        "structured_report_capture",
        started,
        "INFO/WARNING reports on op.call, clean drain, ERROR+CANCELLED returns reports in the error",
    )


def test_memfile_undo_checkpoints_and_rollback(blinder_bin: str) -> None:
    started = time.monotonic()
    with WorkerSession(blinder_bin) as session:
        listed = session.ok(session.request("checkpoint.list"), what="checkpoint.list initial")
        steps = listed.get("steps")
        if not isinstance(steps, list) or not steps:
            raise AssertionError(f"checkpoint.list did not return steps:\n{_dump(listed)}")
        first = steps[0]
        if not isinstance(first, dict) or first.get("index") != 0 or first.get("name") != BASELINE_CHECKPOINT:
            raise AssertionError(
                f"expected {BASELINE_CHECKPOINT!r} at index 0, got:\n{_dump(listed)}"
            )

        session.ok(session.request("exec", {"code": _create_object_code("CubeA")}), what="create CubeA")
        created = session.ok(
            session.request("checkpoint.create", {"name": "after_a"}),
            what="checkpoint.create after_a",
        )
        if created.get("name") != "after_a":
            raise AssertionError(f"checkpoint.create name mismatch:\n{_dump(created)}")

        session.ok(session.request("exec", {"code": _create_object_code("CubeB")}), what="create CubeB")
        both = session.ok(session.request("scene.summary"), what="scene.summary with CubeA+CubeB")
        both_names = _object_names(both)
        if both.get("object_count") != 2 or set(both_names) != {"CubeA", "CubeB"}:
            raise AssertionError(f"expected CubeA and CubeB only, got count={both.get('object_count')} names={both_names}")

        restored = session.ok(
            session.request("checkpoint.restore", {"name": "after_a"}),
            what="checkpoint.restore after_a",
        )
        restored_step = restored.get("restored")
        if not isinstance(restored_step, dict) or restored_step.get("name") != "after_a":
            raise AssertionError(f"restore did not report step 'after_a':\n{_dump(restored)}")
        only_a = session.ok(session.request("scene.summary"), what="scene.summary after restore")
        only_a_names = _object_names(only_a)
        if only_a.get("object_count") != 1 or only_a_names != ["CubeA"]:
            raise AssertionError(f"restore should leave only CubeA, got {only_a_names!r} count={only_a.get('object_count')}")

        bad_code = _create_object_code("CubeBad") + "raise ValueError('fail')\n"
        failed = session.request(
            "exec",
            {"code": bad_code, "rollback_on_error": True},
        )
        err = session.error(failed, ERR_EXECUTION, what="exec rollback_on_error")
        if "ValueError" not in err["message"] or "fail" not in err["message"]:
            raise AssertionError(f"execution error should describe ValueError('fail'):\n{_dump(failed)}")
        data = err.get("data")
        if not isinstance(data, dict) or data.get("rolled_back") is not True:
            raise AssertionError(f"error.data.rolled_back should be true:\n{_dump(failed)}")
        if data.get("exception_type") != "ValueError":
            raise AssertionError(f"error.data.exception_type should be ValueError:\n{_dump(data)}")
        after_rollback = session.ok(session.request("scene.summary"), what="scene.summary after rollback")
        rolled_names = _object_names(after_rollback)
        if after_rollback.get("object_count") != 1 or rolled_names != ["CubeA"] or "CubeBad" in rolled_names:
            raise AssertionError(
                f"rollback should leave only CubeA and drop CubeBad, got {rolled_names!r}"
            )

        reset = session.ok(session.request("scene.reset"), what="scene.reset")
        if reset.get("reset") is not True:
            raise AssertionError(f"scene.reset result.reset is not true:\n{_dump(reset)}")
        reset_scene = reset.get("scene")
        if not isinstance(reset_scene, dict) or reset_scene.get("object_count") != 0 or _object_names(reset_scene) != []:
            raise AssertionError(f"scene.reset did not clear objects:\n{_dump(reset)}")
        reset_ck = reset.get("checkpoints")
        if not isinstance(reset_ck, dict):
            raise AssertionError(f"scene.reset is missing checkpoints:\n{_dump(reset)}")
        reset_steps = reset_ck.get("steps")
        if (
            not isinstance(reset_steps, list)
            or not reset_steps
            or not isinstance(reset_steps[0], dict)
            or reset_steps[0].get("index") != 0
            or reset_steps[0].get("name") != BASELINE_CHECKPOINT
            or reset_ck.get("active_index") != 0
        ):
            raise AssertionError(f"scene.reset did not rebuild {BASELINE_CHECKPOINT!r} at index 0:\n{_dump(reset_ck)}")

        summary = session.ok(session.request("scene.summary"), what="scene.summary after reset")
        listed_again = session.ok(session.request("checkpoint.list"), what="checkpoint.list after reset")
        if summary.get("object_count") != 0 or _object_names(summary) != []:
            raise AssertionError(f"scene is not empty after reset:\n{_dump(summary)}")
        again_steps = listed_again.get("steps")
        if (
            not isinstance(again_steps, list)
            or not again_steps
            or again_steps[0].get("name") != BASELINE_CHECKPOINT
            or again_steps[0].get("index") != 0
            or listed_again.get("active_index") != 0
        ):
            raise AssertionError(f"checkpoint.list after reset is not a fresh baseline:\n{_dump(listed_again)}")

        session.close(shutdown=True)
        session.assert_protocol_stdout_clean()

    _pass(
        "memfile_undo_checkpoints_and_rollback",
        started,
        "baseline, after_a restore drops CubeB, ValueError rolls back CubeBad, scene.reset is empty",
    )


def test_timeout_and_budget_enforcement(blinder_bin: str) -> None:
    started = time.monotonic()
    timeout_code = _create_object_code("TimeoutCube") + "import time\ntime.sleep(5)\n"
    with WorkerSession(blinder_bin) as session:
        failed = session.request(
            "exec",
            {"code": timeout_code, "timeout_s": 0.25, "rollback_on_error": True},
            timeout=30.0,
        )
        err = session.error(failed, ERR_TIMEOUT, what="exec timeout")
        data = err.get("data")
        if not isinstance(data, dict) or data.get("rolled_back") is not True:
            raise AssertionError(f"timeout error.data.rolled_back should be true:\n{_dump(failed)}")
        if "timed out" not in err["message"].lower():
            raise AssertionError(f"timeout message should say the request timed out:\n{_dump(failed)}")

        ping = session.ok(session.request("ping", req_id=70), what="ping after timeout")
        if ping.get("pong") is not True:
            raise AssertionError(f"worker did not answer ping after a timed-out exec:\n{_dump(ping)}")
        summary = session.ok(session.request("scene.summary"), what="scene.summary after timeout rollback")
        names = _object_names(summary)
        if "TimeoutCube" in names or summary.get("object_count") != 0:
            raise AssertionError(
                f"TimeoutCube should have been rolled back, scene has count={summary.get('object_count')} names={names}"
            )
        session.close(shutdown=True)
        session.assert_protocol_stdout_clean()

    budget_code = (
        "import bpy\n"
        "for name in ('Budget1', 'Budget2', 'Budget3'):\n"
        "    mesh = bpy.data.meshes.new(name + 'Mesh')\n"
        "    obj = bpy.data.objects.new(name, mesh)\n"
        "    bpy.context.scene.collection.objects.link(obj)\n"
    )
    with WorkerSession(blinder_bin, ["--max-objects", "2"]) as session:
        info = session.ok(session.request("info"), what="info with --max-objects 2")
        limits = info.get("limits")
        if not isinstance(limits, dict) or limits.get("max_objects") != 2:
            raise AssertionError(f"info.limits.max_objects should be 2:\n{_dump(info)}")
        failed = session.request(
            "exec",
            {"code": budget_code, "rollback_on_error": True},
        )
        err = session.error(failed, ERR_BUDGET_EXCEEDED, what="exec object budget")
        data = err.get("data")
        if not isinstance(data, dict) or data.get("rolled_back") is not True:
            raise AssertionError(f"budget error.data.rolled_back should be true:\n{_dump(failed)}")
        if data.get("budget") != "objects":
            raise AssertionError(f"budget error should name the objects budget:\n{_dump(data)}")
        summary = session.ok(session.request("scene.summary"), what="scene.summary after budget rollback")
        count = summary.get("object_count")
        names = _object_names(summary)
        if not isinstance(count, int) or count > 2 or any(name.startswith("Budget") for name in names):
            raise AssertionError(
                f"object count should stay <= 2 with the new objects rolled back, got count={count} names={names}"
            )
        session.close(shutdown=True)
        session.assert_protocol_stdout_clean()

    _pass(
        "timeout_and_budget_enforcement",
        started,
        "timeout -32001 rolls back and the worker still pings; max-objects 2 returns -32002 and stays <= 2",
    )


def _wait_for_ready(path: str, proc: subprocess.Popen[str], pumps: list[_PipePump], timeout: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as fh:
                payload = json.load(fh)
            if not isinstance(payload, dict):
                raise AssertionError(f"ready file is not a JSON object: {payload!r}")
            return payload
        if proc.poll() is not None:
            text = "\n".join(pump.text() for pump in pumps)
            raise AssertionError(
                f"worker exited {proc.returncode} before writing {path}.\n{_tail(text)}"
            )
        time.sleep(0.05)
    text = "\n".join(pump.text() for pump in pumps)
    raise AssertionError(f"timed out after {timeout:.1f}s waiting for ready file {path}.\n{_tail(text)}")


def test_unix_socket_transport_and_persistence(blinder_bin: str) -> None:
    started = time.monotonic()
    proc: subprocess.Popen[str] | None = None
    pumps: list[_PipePump] = []
    clients: list[UnixClient] = []
    tmpdir = tempfile.mkdtemp(prefix="blinder_worker_")
    try:
        sock_path = os.path.join(tmpdir, "blinder.sock")
        ready_path = os.path.join(tmpdir, "ready.json")
        glb_path = os.path.join(tmpdir, "sock.glb")
        proc = subprocess.Popen(
                [
                    blinder_bin,
                    "-c",
                    "serve",
                    "--socket",
                    sock_path,
                    "--ready-file",
                    ready_path,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                start_new_session=True,
            )
        assert proc.stdout is not None and proc.stderr is not None
        pumps = [_PipePump(proc.stdout), _PipePump(proc.stderr)]

        ready = _wait_for_ready(ready_path, proc, pumps, STARTUP_TIMEOUT_S)
        if ready.get("ready") is not True:
            raise AssertionError(f"ready file ready flag is not true:\n{_dump(ready)}")
        if ready.get("transport") != "unix":
            raise AssertionError(f"ready file transport should be 'unix':\n{_dump(ready)}")
        if ready.get("protocol_version") != PROTOCOL_VERSION:
            raise AssertionError(f"ready file protocol_version mismatch:\n{_dump(ready)}")
        if ready.get("socket_path") != sock_path:
            raise AssertionError(
                f"ready file socket_path is {ready.get('socket_path')!r}, expected {sock_path!r}"
            )
        if ready.get("pid") != proc.pid:
            raise AssertionError(f"ready file pid {ready.get('pid')!r} != worker pid {proc.pid}")
        if not os.path.exists(sock_path):
            raise AssertionError(f"socket path was not created: {sock_path}")
        mode = stat.S_IMODE(os.stat(sock_path).st_mode)
        if mode != 0o600:
            raise AssertionError(f"socket mode is {mode:#o}, expected 0o600")
        if not stat.S_ISSOCK(os.stat(sock_path).st_mode):
            raise AssertionError(f"socket path is not a unix socket: {sock_path}")

        export_code = (
            _create_object_code("SockCube")
            + "import bpy\n"
            + f"bpy.ops.export_scene.gltf(filepath={glb_path!r}, export_format='GLB')\n"
        )
        client1 = UnixClient(sock_path)
        clients.append(client1)
        created = client1.request("exec", {"code": export_code}, timeout=STARTUP_TIMEOUT_S)
        if "error" in created:
            raise AssertionError(f"client 1 exec failed:\n{_dump(created)}\n{_tail(pumps[1].text())}")
        client1.close()

        client2 = UnixClient(sock_path)
        clients.append(client2)
        summary_resp = client2.request("scene.summary")
        if "error" in summary_resp:
            raise AssertionError(f"client 2 scene.summary failed:\n{_dump(summary_resp)}")
        summary = summary_resp["result"]
        names = _object_names(summary)
        if "SockCube" not in names:
            raise AssertionError(
                f"SockCube did not persist across unix connections, objects={names!r}\n{_dump(summary)}"
            )
        if not os.path.isfile(glb_path):
            raise AssertionError(f"exported glb is missing: {glb_path}")
        with open(glb_path, "rb") as fh:
            magic = fh.read(4)
        if magic != b"glTF":
            raise AssertionError(f"{glb_path} does not start with a glTF header, got {magic!r}")

        shutdown = client2.request("shutdown")
        if "error" in shutdown:
            raise AssertionError(f"shutdown failed:\n{_dump(shutdown)}")
        result = shutdown.get("result")
        if not isinstance(result, dict) or result.get("shutting_down") is not True:
            raise AssertionError(f"shutdown result should set shutting_down true:\n{_dump(shutdown)}")
        client2.close()

        try:
            returncode = proc.wait(timeout=60.0)
        except subprocess.TimeoutExpired as exc:
            raise AssertionError("worker did not exit within 60s after shutdown") from exc
        if returncode != 0:
            raise AssertionError(
                f"worker exit code was {returncode}, expected 0.\n"
                f"stdout:\n{_tail(pumps[0].text())}\nstderr:\n{_tail(pumps[1].text())}"
            )
        if os.path.exists(sock_path):
            raise AssertionError(f"socket file was not unlinked after shutdown: {sock_path}")
    finally:
        for client in clients:
            client.close()
        if proc is not None and proc.poll() is None:
            _kill_process_group(proc)
        for pump in pumps:
            pump.join()
        shutil.rmtree(tmpdir, ignore_errors=True)

    _pass(
        "unix_socket_transport_and_persistence",
        started,
        "ready.json transport=unix mode 0600; SockCube and glTF survive a second client; socket unlinked",
    )


def test_hardening_edge_cases(blinder_bin: str) -> None:
    """Verify timeout BaseException isolation, sys.stdin isolation, max-line-bytes, and SIGTERM."""
    started = time.monotonic()

    # 1. Timeout cannot be swallowed by `except Exception:`, stdin is isolated, oversized line rejected.
    with WorkerSession(blinder_bin, extra_args=["--max-line-bytes", "512"]) as client:
        # Attempt to swallow timeout via `except Exception:`.
        swallow_resp = client.request(
            "exec",
            {
                "code": (
                    "import time\n"
                    "try:\n"
                    "    time.sleep(5)\n"
                    "except Exception:\n"
                    "    result = 'swallowed'\n"
                ),
                "timeout_s": 0.25,
            },
            timeout=10.0,
        )
        client.error(swallow_resp, -32001, what="timeout must not be swallowed by except Exception")

        # Attempt to steal the next JSON-RPC request via `sys.stdin.read()`.
        # Pipeline both requests back-to-back before reading either response.
        req_a = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 701,
                "method": "exec",
                "params": {"code": "import sys\nresult = sys.stdin.read()\n"},
            }
        )
        req_b = json.dumps({"jsonrpc": "2.0", "id": 702, "method": "ping", "params": {}})
        client._write(req_a + "\n" + req_b + "\n")
        resp_a = client.read_response(15.0, what="pipelined stdin exec")
        resp_b = client.read_response(15.0, what="pipelined ping")
        if resp_a.get("id") != 701 or resp_a.get("result", {}).get("result") != "":
            raise AssertionError(f"sys.stdin inside exec should return empty string:\n{_dump(resp_a)}")
        if resp_b.get("id") != 702 or resp_b.get("result", {}).get("pong") is not True:
            raise AssertionError(f"pipelined ping was stolen or corrupted:\n{_dump(resp_b)}")

        # Oversized frame (> 512 bytes) returns -32600 without killing the worker.
        oversized = '{"jsonrpc":"2.0","id":703,"method":"ping","params":{"pad":"' + ("x" * 700) + '"}}\n'
        over_resp = client.send_raw(oversized, timeout=15.0, what="oversized frame")
        client.error(over_resp, -32600, what="oversized frame should return -32600")

        alive = client.ok(client.request("ping"), what="ping after oversized frame")
        if alive.get("pong") is not True:
            raise AssertionError(f"worker not alive after oversized frame:\n{_dump(alive)}")

    # 2. SIGTERM interrupts an idle stdio worker cleanly with exit code 0.
    with WorkerSession(blinder_bin) as sig_client:
        ping = sig_client.ok(sig_client.request("ping"), what="ping before SIGTERM")
        if ping.get("pong") is not True:
            raise AssertionError(f"unexpected ping reply before SIGTERM:\n{_dump(ping)}")
        sig_client.proc.send_signal(signal.SIGTERM)
        rc = sig_client.proc.wait(timeout=15.0)
        if rc != 0:
            raise AssertionError(
                f"SIGTERM expected clean exit 0, got {rc}.\n{sig_client._diagnostics()}"
            )

    _pass(
        "hardening_edge_cases",
        started,
        "BaseException timeout uncatchable by Exception; stdin isolated; oversized frame -32600; SIGTERM exits 0",
    )


def _pass(name: str, started: float, detail: str) -> None:
    elapsed = time.monotonic() - started
    print(f"[PASS] {name} ({elapsed:.3f}s): {detail}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder persistent worker end-to-end tests.")
    parser.add_argument("blinder_bin", help="Path to the built blinder executable.")
    args = parser.parse_args()

    blinder_bin = os.path.abspath(args.blinder_bin)
    if not os.path.isfile(blinder_bin):
        print(f"Error: blinder executable not found: {blinder_bin}", file=sys.stderr)
        return 2
    if not os.access(blinder_bin, os.X_OK):
        print(f"Error: blinder executable is not executable: {blinder_bin}", file=sys.stderr)
        return 2

    test_serve_help(blinder_bin)
    test_stdio_basic_and_fd_isolation(blinder_bin)
    test_protocol_errors_and_notifications(blinder_bin)
    test_structured_report_capture(blinder_bin)
    test_memfile_undo_checkpoints_and_rollback(blinder_bin)
    test_timeout_and_budget_enforcement(blinder_bin)
    test_unix_socket_transport_and_persistence(blinder_bin)
    test_hardening_edge_cases(blinder_bin)
    print("All Blinder worker tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
