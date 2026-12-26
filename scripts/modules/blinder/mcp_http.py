# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP Streamable HTTP transport (`2025-03-26` / `2025-06-18` / `2025-11-25`).

Serves Blinder's MCP JSON-RPC dispatcher over a single HTTP endpoint using only
the Python standard library. HTTP accept threads queue requests; the main thread
runs `blinder.data`, `blinder.ops`, and Cycles so those APIs stay main-thread safe.
A second client can poll GET `/jobs` or `blinder_session_jobs` while a job runs.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import os
import secrets
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, TextIO
from urllib.parse import urlparse

from .mcp import SUPPORTED_MCP_VERSIONS, _json_text_block, _process_mcp_line
from .protocol import to_jsonable
from .server import _isolate_stdio_protocol_stream
from .session_queue import (
    SESSION_QUEUE,
    SessionJob,
    is_session_poll_request,
    status as session_status,
    tool_name_from_rpc,
)

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
SESSION_HEADER = "Mcp-Session-Id"
PROTOCOL_VERSION_HEADER = "MCP-Protocol-Version"
DEFAULT_HTTP_PATH = "/mcp"
DEFAULT_HTTP_HOST = "127.0.0.1"
DEFAULT_HTTP_PORT = 8765
HANDLE_REQUEST_TIMEOUT_S = 0.5
JOB_ID_HEADER = "Blinder-Job-Id"
ASYNC_HEADER = "Blinder-Async"
_CORS_ALLOW_HEADERS = (
    "Authorization, Content-Type, Accept, Mcp-Session-Id, MCP-Protocol-Version, "
    "Last-Event-ID, Blinder-Async, Blinder-Job-Id"
)
_CORS_EXPOSE_HEADERS = "Mcp-Session-Id, Blinder-Job-Id"
_CORS_MAX_AGE = "600"


def resolve_auth_token(cli_token: str | None) -> str | None:
    """Return the configured bearer token from CLI or `BLINDER_MCP_AUTH_TOKEN`."""
    if isinstance(cli_token, str) and cli_token:
        return cli_token
    env_token = os.environ.get("BLINDER_MCP_AUTH_TOKEN")
    if isinstance(env_token, str) and env_token:
        return env_token
    return None


def is_loopback_host(host: str) -> bool:
    """True when `host` is a loopback bind address."""
    raw = (host or "").strip().lower()
    if raw in LOOPBACK_HOSTS:
        return True
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    try:
        return ipaddress.ip_address(raw).is_loopback
    except ValueError:
        return False


def validate_http_bind(host: str, auth_token: str | None, allow_unauthenticated: bool) -> str | None:
    """Return an error message when a non-loopback bind lacks authentication."""
    if is_loopback_host(host):
        return None
    if auth_token:
        return None
    if allow_unauthenticated:
        return None
    return (
        f"Refusing to bind MCP HTTP transport to non-loopback host {host!r} without "
        "an auth token. Pass --auth-token, set BLINDER_MCP_AUTH_TOKEN, or explicitly "
        "pass --allow-unauthenticated."
    )


def normalize_http_path(path: str | None) -> str:
    raw = (path or DEFAULT_HTTP_PATH).strip() or DEFAULT_HTTP_PATH
    if not raw.startswith("/"):
        raw = "/" + raw
    if raw != "/" and raw.endswith("/"):
        raw = raw.rstrip("/")
    return raw


def _display_host(host: str) -> str:
    if host in ("0.0.0.0", "::", ""):
        return "127.0.0.1"
    return host


def format_http_url(host: str, port: int, path: str) -> str:
    display = _display_host(host)
    if ":" in display and not display.startswith("["):
        display = f"[{display}]"
    return f"http://{display}:{int(port)}{normalize_http_path(path)}"


def tokens_equal(left: str, right: str) -> bool:
    """Constant-time comparison that does not leak length via early return."""
    left_b = left.encode("utf-8")
    right_b = right.encode("utf-8")
    if len(left_b) != len(right_b):
        hmac.compare_digest(left_b, left_b)
        return False
    return hmac.compare_digest(left_b, right_b)


def origin_is_trusted(origin: str, bind_host: str) -> bool:
    """Allow missing handling separately; reject untrusted browser Origin values."""
    if not origin or origin == "null":
        return False
    parsed = urlparse(origin)
    if parsed.scheme not in ("http", "https"):
        return False
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        return False
    if is_loopback_host(hostname):
        return True
    bind = (bind_host or "").strip().lower()
    if bind and hostname == bind and not is_loopback_host(bind):
        return True
    return False


class _NullWriter:
    """Discard protocol-stream writes when the HTTP response is a single JSON object."""

    def write(self, _data: str) -> int:
        return 0

    def flush(self) -> None:
        return None


class _SseFrameWriter:
    """Adapt `BlinderMcpServer.emit_progress` newline frames into SSE `message` events."""

    def __init__(self, handler: BaseHTTPRequestHandler) -> None:
        self._handler = handler
        self._buf = ""

    def write(self, data: str) -> int:
        self._buf += data
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            if line:
                self._emit(line)
        return len(data)

    def flush(self) -> None:
        try:
            self._handler.wfile.flush()
        except OSError:
            pass

    def _emit(self, payload: str) -> None:
        frame = f"event: message\ndata: {payload}\n\n".encode("utf-8")
        self._handler.wfile.write(frame)
        self._handler.wfile.flush()


class _HttpSessionState:
    def __init__(self) -> None:
        self.session_id: str | None = None
        self._lock = threading.Lock()

    @property
    def active(self) -> bool:
        with self._lock:
            return self.session_id is not None

    def create(self) -> str:
        with self._lock:
            self.session_id = secrets.token_urlsafe(24)
            return self.session_id

    def clear(self) -> None:
        with self._lock:
            self.session_id = None

    def matches(self, presented: str | None) -> bool:
        with self._lock:
            current = self.session_id
        if not current or not presented:
            return False
        return tokens_equal(current, presented)

    def current(self) -> str | None:
        with self._lock:
            return self.session_id


def _make_http_server_class(host: str) -> type[ThreadingHTTPServer]:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET

    class _McpHTTPServer(ThreadingHTTPServer):
        address_family = family
        allow_reuse_address = True
        daemon_threads = True

    return _McpHTTPServer


def _request_path(handler: BaseHTTPRequestHandler) -> str:
    parsed = urlparse(handler.path)
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    return path


def _header(handler: BaseHTTPRequestHandler, name: str) -> str | None:
    value = handler.headers.get(name)
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _accepts_event_stream(handler: BaseHTTPRequestHandler) -> bool:
    accept = handler.headers.get("Accept", "")
    return "text/event-stream" in accept.lower()


def _progress_token_from_body(raw_body: str) -> Any:
    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    params = payload.get("params")
    if not isinstance(params, dict):
        return None
    meta = params.get("_meta")
    if isinstance(meta, dict) and "progressToken" in meta:
        return meta.get("progressToken")
    return None


def _method_from_body(raw_body: str) -> str | None:
    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError:
        return None
    if isinstance(payload, dict) and isinstance(payload.get("method"), str):
        return payload.get("method")
    return None


def _is_jsonrpc_response_or_notification(raw_body: str) -> tuple[bool, bool]:
    """Return `(is_notification, is_response)` for Streamable HTTP POST bodies."""
    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError:
        return False, False
    if not isinstance(payload, dict):
        return False, False
    if "method" not in payload and ("result" in payload or "error" in payload):
        return False, True
    if "id" not in payload and isinstance(payload.get("method"), str):
        return True, False
    return False, False


class _McpHttpHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "BlinderMCP/1.0"

    mcp_server: Any
    session: _HttpSessionState
    mcp_path: str
    bind_host: str
    auth_token: str | None
    max_line_bytes: int

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("mcp-http: " + (fmt % args) + "\n")

    def do_GET(self) -> None:  # noqa: N802
        if not self._guard_origin():
            return
        path = _request_path(self)
        if path == "/health":
            self._handle_health()
            return
        if path == "/jobs" or path.startswith("/jobs/"):
            if not self._guard_auth():
                return
            self._handle_jobs_get(path)
            return
        if path == self.mcp_path:
            self._send_empty(
                405,
                extra_headers={"Allow": "POST, DELETE"},
            )
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if not self._guard_origin():
            return
        if not self._guard_auth():
            return
        path = _request_path(self)
        if path != self.mcp_path:
            self._send_json(404, {"error": "not found"})
            return
        self._handle_mcp_post()

    def do_DELETE(self) -> None:  # noqa: N802
        if not self._guard_origin():
            return
        if not self._guard_auth():
            return
        path = _request_path(self)
        if path != self.mcp_path:
            self._send_json(404, {"error": "not found"})
            return
        self._handle_mcp_delete()

    def do_PUT(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_PATCH(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_OPTIONS(self) -> None:  # noqa: N802
        if not self._guard_origin():
            return
        path = _request_path(self)
        if path == self.mcp_path:
            allow = "POST, DELETE, OPTIONS"
        elif path == "/health":
            allow = "GET, OPTIONS"
        else:
            self._send_json(404, {"error": "not found"})
            return
        extra = {"Allow": allow}
        extra.update(self._cors_headers(preflight=True, allow_methods=allow))
        self._send_empty(204, extra_headers=extra)

    def _method_not_allowed(self) -> None:
        if not self._guard_origin():
            return
        path = _request_path(self)
        if path == self.mcp_path:
            self._send_empty(405, extra_headers={"Allow": "POST, DELETE"})
            return
        if path == "/health":
            self._send_empty(405, extra_headers={"Allow": "GET"})
            return
        if path == "/jobs" or path.startswith("/jobs/"):
            self._send_empty(405, extra_headers={"Allow": "GET"})
            return
        self._send_json(404, {"error": "not found"})

    def _guard_origin(self) -> bool:
        origin = _header(self, "Origin")
        if origin is None:
            return True
        if origin_is_trusted(origin, self.bind_host):
            return True
        self._send_json(403, {"error": "forbidden origin"})
        return False

    def _guard_auth(self) -> bool:
        token = self.auth_token
        if not token:
            return True
        header = _header(self, "Authorization") or ""
        scheme, _, presented = header.partition(" ")
        if scheme.lower() != "bearer" or not presented or not tokens_equal(presented, token):
            self._send_empty(
                401,
                extra_headers={"WWW-Authenticate": 'Bearer realm="blinder-mcp"'},
            )
            return False
        return True

    def _guard_protocol_version(self, *, initializing: bool) -> bool:
        version = _header(self, PROTOCOL_VERSION_HEADER)
        if version is None:
            return True
        if version in SUPPORTED_MCP_VERSIONS:
            return True
        if initializing and version == "2024-11-05":
            return True
        self._send_json(400, {"error": f"unsupported MCP-Protocol-Version {version!r}"})
        return False

    def _handle_health(self) -> None:
        queue = SESSION_QUEUE.snapshot()
        payload = {
            "ok": True,
            "transport": "http",
            "protocol_version": self.mcp_server.protocol_version,
            "session_active": self.session.active,
            "queue": {
                "current": queue.get("current"),
                "counts": queue.get("counts"),
            },
        }
        self._send_json(200, payload)

    def _handle_jobs_get(self, path: str) -> None:
        include_result = "include_result=1" in (urlparse(self.path).query or "")
        if path == "/jobs":
            self._send_json(200, SESSION_QUEUE.snapshot())
            return
        job_id = path[len("/jobs/") :]
        if not job_id or "/" in job_id:
            self._send_json(404, {"error": "not found"})
            return
        payload = SESSION_QUEUE.snapshot(job_id, include_result=include_result)
        status = 200 if payload.get("ok") else 404
        self._send_json(status, payload)

    def _read_body(self) -> bytes | None:
        length_raw = self.headers.get("Content-Length")
        if length_raw is None:
            self._send_json(411, {"error": "Content-Length required"})
            return None
        try:
            length = int(length_raw)
        except ValueError:
            self._send_json(400, {"error": "invalid Content-Length"})
            return None
        if length < 0:
            self._send_json(400, {"error": "invalid Content-Length"})
            return None
        if length > self.max_line_bytes:
            self._send_json(
                413,
                {"error": f"request body exceeds max_line_bytes ({self.max_line_bytes})"},
            )
            return None
        body = self.rfile.read(length)
        if len(body) != length:
            self._send_json(400, {"error": "truncated request body"})
            return None
        return body

    def _session_header(self) -> str | None:
        return _header(self, SESSION_HEADER)

    def _require_session(self, *, initializing: bool) -> bool:
        presented = self._session_header()
        if initializing:
            if presented is None:
                return True
            if self.session.matches(presented):
                return True
            self._send_json(404, {"error": "unknown session"})
            return False
        if presented is None:
            if self.session.active:
                self._send_json(400, {"error": "Mcp-Session-Id required"})
                return False
            self._send_json(400, {"error": "session not initialized"})
            return False
        if self.session.matches(presented):
            return True
        self._send_json(404, {"error": "unknown session"})
        return False

    def _handle_mcp_delete(self) -> None:
        presented = self._session_header()
        if presented is None:
            self._send_json(400, {"error": "Mcp-Session-Id required"})
            return
        if not self.session.matches(presented):
            self._send_json(404, {"error": "unknown session"})
            return
        self.session.clear()
        self._send_empty(204)

    def _handle_mcp_post(self) -> None:
        body = self._read_body()
        if body is None:
            return
        try:
            raw_text = body.decode("utf-8")
        except UnicodeDecodeError:
            self._send_json(400, {"error": "request body must be UTF-8"})
            return
        stripped = raw_text.strip()
        if not stripped:
            self._send_json(400, {"error": "empty JSON-RPC body"})
            return

        method = _method_from_body(stripped)
        initializing = method == "initialize"
        if not self._guard_protocol_version(initializing=initializing):
            return
        if not self._require_session(initializing=initializing):
            return

        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            self._send_json(400, {"error": "invalid JSON"})
            return
        if not isinstance(payload, dict):
            self._send_json(400, {"error": "JSON-RPC body must be an object"})
            return

        is_notification, is_response = _is_jsonrpc_response_or_notification(stripped)
        if is_response:
            extra = {}
            if self.session.session_id:
                extra[SESSION_HEADER] = self.session.session_id
            self._send_empty(202, extra_headers=extra)
            return

        if is_session_poll_request(payload):
            self._handle_session_poll(payload)
            return

        wants_async = (not initializing) and _wants_async(self)
        wants_sse = (
            (not is_notification)
            and (not initializing)
            and (not wants_async)
            and _accepts_event_stream(self)
            and _progress_token_from_body(stripped) is not None
        )

        session_id = self.session.current()
        writer: Any
        if wants_sse:
            self._begin_sse(session_id)
            writer = _SseFrameWriter(self)
        else:
            writer = _NullWriter()

        job = SessionJob(
            raw_line=stripped,
            method=method,
            tool=tool_name_from_rpc(payload),
            wants_sse=wants_sse,
            writer=writer,
            initializing=initializing,
            is_notification=is_notification,
        )
        SESSION_QUEUE.submit(job)

        extra_base = {JOB_ID_HEADER: job.job_id}
        if wants_async:
            if session_id:
                extra_base[SESSION_HEADER] = session_id
            body = json.dumps(
                {
                    "ok": True,
                    "job_id": job.job_id,
                    "status": job.status,
                    "poll": f"/jobs/{job.job_id}",
                },
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")
            self._send_raw(202, body, "application/json", extra_headers=extra_base)
            return

        job.wait()
        response = job.response
        if initializing and response is not None:
            try:
                parsed_response = json.loads(response)
            except json.JSONDecodeError:
                parsed_response = None
            if isinstance(parsed_response, dict) and "result" in parsed_response:
                session_id = self.session.create()
        extra = dict(extra_base)
        if session_id:
            extra[SESSION_HEADER] = session_id
        if wants_sse:
            if response is not None:
                writer.write(response + "\n")
                writer.flush()
            return
        if is_notification or response is None:
            self._send_empty(202, extra_headers=extra)
            return
        if job.status == "failed" and response is None:
            self._send_json(500, {"error": job.error or "job failed"})
            return
        self._send_raw(200, response.encode("utf-8"), "application/json", extra_headers=extra)

    def _handle_session_poll(self, payload: dict[str, Any]) -> None:
        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if params.get("name") == "blinder_invoke":
            nested = arguments.get("arguments")
            arguments = nested if isinstance(nested, dict) else {}
        report = session_status(
            job_id=arguments.get("job_id"),
            include_result=bool(arguments.get("include_result", False)),
        )
        result = {"content": [_json_text_block(report)], "isError": not bool(report.get("ok", True))}
        if getattr(self.mcp_server, "protocol_version", "") >= "2025-06-18":
            structured = to_jsonable(report)
            if not isinstance(structured, dict):
                structured = {"result": structured}
            result["structuredContent"] = structured
        body = {
            "jsonrpc": "2.0",
            "id": payload.get("id"),
            "result": result,
        }
        extra = {}
        session_id = self.session.current()
        if session_id:
            extra[SESSION_HEADER] = session_id
        self._send_raw(
            200,
            json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8"),
            "application/json",
            extra_headers=extra,
        )

    def _begin_sse(self, session_id: str | None) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        if session_id:
            self.send_header(SESSION_HEADER, session_id)
        for key, value in self._cors_headers().items():
            self.send_header(key, value)
        self.end_headers()

    def _cors_headers(self, *, preflight: bool = False, allow_methods: str | None = None) -> dict[str, str]:
        origin = _header(self, "Origin")
        if origin is None or not origin_is_trusted(origin, self.bind_host):
            return {}
        headers = {
            "Access-Control-Allow-Origin": origin,
            "Vary": "Origin",
            "Access-Control-Expose-Headers": _CORS_EXPOSE_HEADERS,
        }
        if preflight:
            headers["Access-Control-Allow-Methods"] = allow_methods or "GET, POST, DELETE, OPTIONS"
            requested = _header(self, "Access-Control-Request-Headers")
            headers["Access-Control-Allow-Headers"] = requested or _CORS_ALLOW_HEADERS
            headers["Access-Control-Max-Age"] = _CORS_MAX_AGE
        return headers

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self._send_raw(status, body, "application/json")

    def _send_empty(self, status: int, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        headers = self._cors_headers()
        if extra_headers:
            headers.update(extra_headers)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send_raw(
        self,
        status: int,
        body: bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        headers = self._cors_headers()
        if extra_headers:
            headers.update(extra_headers)
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)


def _wants_async(handler: BaseHTTPRequestHandler) -> bool:
    flag = (_header(handler, ASYNC_HEADER) or "").strip().lower()
    if flag in ("1", "true", "yes", "on"):
        return True
    prefer = (_header(handler, "Prefer") or "").lower()
    return "respond-async" in prefer


def process_session_job(mcp_server: Any, job: SessionJob) -> None:
    """Run one queued MCP request on the main thread."""
    previous_writer = mcp_server._protocol_writer
    try:
        mcp_server.bind_protocol_writer(job.writer if job.writer is not None else _NullWriter())
        job.response = _process_mcp_line(mcp_server, job.raw_line)
        job.status = "done"
        job.progress = 1.0
        job.message = "done"
    except Exception as exc:
        job.status = "failed"
        job.error = f"{type(exc).__name__}: {exc}"
        job.message = "failed"
        raise
    finally:
        if previous_writer is not None:
            mcp_server.bind_protocol_writer(previous_writer)
        else:
            mcp_server._protocol_writer = None


def _bind_handler(
    mcp_server: Any,
    session: _HttpSessionState,
    *,
    mcp_path: str,
    bind_host: str,
    auth_token: str | None,
    max_line_bytes: int,
) -> type[_McpHttpHandler]:
    class Handler(_McpHttpHandler):
        pass

    Handler.mcp_server = mcp_server
    Handler.session = session
    Handler.mcp_path = mcp_path
    Handler.bind_host = bind_host
    Handler.auth_token = auth_token
    Handler.max_line_bytes = max_line_bytes
    return Handler


def serve_mcp_http(
    mcp_server: Any,
    *,
    host: str = DEFAULT_HTTP_HOST,
    port: int = DEFAULT_HTTP_PORT,
    path: str = DEFAULT_HTTP_PATH,
    auth_token: str | None = None,
    max_line_bytes: int = 16 * 1024 * 1024,
    ready_file: str | None = None,
    ready_stream: TextIO | None = None,
) -> None:
    """Serve MCP Streamable HTTP until shutdown is requested.

    Accept threads queue JSON-RPC work. This function drains that queue on the
    caller thread so `blinder.data` and Cycles stay main-thread safe.
    """
    mcp_path = normalize_http_path(path)
    session = _HttpSessionState()
    SESSION_QUEUE.reset()
    handler_cls = _bind_handler(
        mcp_server,
        session,
        mcp_path=mcp_path,
        bind_host=host,
        auth_token=auth_token,
        max_line_bytes=max_line_bytes,
    )
    server_cls = _make_http_server_class(host)
    httpd = server_cls((host, int(port)), handler_cls)
    httpd.timeout = HANDLE_REQUEST_TIMEOUT_S
    bound_host, bound_port = httpd.server_address[0], int(httpd.server_address[1])
    ready = {
        "transport": "http",
        "url": format_http_url(bound_host if bound_host else host, bound_port, mcp_path),
        "host": host,
        "port": bound_port,
        "path": mcp_path,
        "auth_required": bool(auth_token),
    }
    stream = ready_stream if ready_stream is not None else sys.stdout
    stream.write(json.dumps(ready, separators=(",", ":"), ensure_ascii=False) + "\n")
    stream.flush()

    if ready_file:
        parent = os.path.dirname(os.path.abspath(ready_file))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(ready_file, "w", encoding="utf-8") as fh:
            json.dump({"ready": True, **ready}, fh, separators=(",", ":"))
            fh.write("\n")

    proto_out = None
    try:
        proto_out = _isolate_stdio_protocol_stream()
    except Exception:
        proto_out = None

    acceptor = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True)
    acceptor.start()
    try:
        while not mcp_server.worker.shutdown_requested:
            SESSION_QUEUE.run_one(lambda job: process_session_job(mcp_server, job), timeout=HANDLE_REQUEST_TIMEOUT_S)
    finally:
        SESSION_QUEUE.fail_pending("server shutting down")
        try:
            httpd.shutdown()
        except Exception:
            pass
        try:
            httpd.server_close()
        except OSError:
            pass
        acceptor.join(timeout=2.0)
        if proto_out is not None:
            try:
                proto_out.flush()
                proto_out.close()
            except OSError:
                pass
