# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP Streamable HTTP transport (`2025-03-26` / `2025-06-18` / `2025-11-25`).

Serves Blinder's MCP JSON-RPC dispatcher over a single HTTP endpoint using only
the Python standard library. The HTTP server runs on the main thread so
`blinder.data`, `blinder.ops`, and Cycles stay main-thread safe.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import os
import secrets
import socket
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, TextIO
from urllib.parse import urlparse

from .mcp import SUPPORTED_MCP_VERSIONS, _process_mcp_line
from .server import _isolate_stdio_protocol_stream

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
SESSION_HEADER = "Mcp-Session-Id"
PROTOCOL_VERSION_HEADER = "MCP-Protocol-Version"
DEFAULT_HTTP_PATH = "/mcp"
DEFAULT_HTTP_HOST = "127.0.0.1"
DEFAULT_HTTP_PORT = 8765
HANDLE_REQUEST_TIMEOUT_S = 0.5
_CORS_ALLOW_HEADERS = (
    "Authorization, Content-Type, Accept, Mcp-Session-Id, MCP-Protocol-Version, Last-Event-ID"
)
_CORS_EXPOSE_HEADERS = "Mcp-Session-Id"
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

    @property
    def active(self) -> bool:
        return self.session_id is not None

    def create(self) -> str:
        self.session_id = secrets.token_urlsafe(24)
        return self.session_id

    def clear(self) -> None:
        self.session_id = None

    def matches(self, presented: str | None) -> bool:
        if not self.session_id or not presented:
            return False
        return tokens_equal(self.session_id, presented)


def _make_http_server_class(host: str) -> type[HTTPServer]:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET

    class _McpHTTPServer(HTTPServer):
        address_family = family
        allow_reuse_address = True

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
        payload = {
            "ok": True,
            "transport": "http",
            "protocol_version": self.mcp_server.protocol_version,
            "session_active": self.session.active,
        }
        self._send_json(200, payload)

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
        self.mcp_server.initialized = False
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

        wants_sse = (
            (not is_notification)
            and (not initializing)
            and _accepts_event_stream(self)
            and _progress_token_from_body(stripped) is not None
        )

        previous_writer = self.mcp_server._protocol_writer
        session_id = self.session.session_id

        try:
            if wants_sse:
                self._begin_sse(session_id)
                writer: Any = _SseFrameWriter(self)
                self.mcp_server.bind_protocol_writer(writer)
                response = _process_mcp_line(self.mcp_server, stripped)
                if response is not None:
                    writer.write(response + "\n")
                    writer.flush()
                return

            self.mcp_server.bind_protocol_writer(_NullWriter())
            response = _process_mcp_line(self.mcp_server, stripped)
            if initializing and response is not None:
                try:
                    parsed_response = json.loads(response)
                except json.JSONDecodeError:
                    parsed_response = None
                if isinstance(parsed_response, dict) and "result" in parsed_response:
                    session_id = self.session.create()
            if is_notification or response is None:
                extra = {}
                if session_id:
                    extra[SESSION_HEADER] = session_id
                self._send_empty(202, extra_headers=extra)
                return
            extra = {}
            if session_id:
                extra[SESSION_HEADER] = session_id
            self._send_raw(200, response.encode("utf-8"), "application/json", extra_headers=extra)
        finally:
            if previous_writer is not None:
                self.mcp_server.bind_protocol_writer(previous_writer)
            else:
                self.mcp_server._protocol_writer = None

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
    """Serve MCP Streamable HTTP on the main thread until shutdown is requested."""
    mcp_path = normalize_http_path(path)
    session = _HttpSessionState()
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

    try:
        while not mcp_server.worker.shutdown_requested:
            httpd.handle_request()
    finally:
        try:
            httpd.server_close()
        except OSError:
            pass
        if proto_out is not None:
            try:
                proto_out.flush()
                proto_out.close()
            except OSError:
                pass
