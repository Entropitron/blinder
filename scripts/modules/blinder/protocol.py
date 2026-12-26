# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""JSON-RPC 2.0 protocol helpers and error codes for Blinder's persistent worker."""

from __future__ import annotations

import json
import math
from typing import Any

PROTOCOL_VERSION = "1.0"

# Standard JSON-RPC 2.0 error codes.
ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_INTERNAL = -32603

# Blinder application-specific error codes (-32000..-32099).
ERR_EXECUTION = -32000
ERR_TIMEOUT = -32001
ERR_BUDGET_EXCEEDED = -32002
ERR_CHECKPOINT = -32003
ERR_OPERATOR = -32004
ERR_VALIDATION = -32005


class RpcError(Exception):
    """Structured JSON-RPC error raised by worker handlers."""

    def __init__(self, code: int, message: str, data: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = int(code)
        self.message = str(message)
        self.data = data if data is not None else {}


def rpc_error_id_and_data(exc: RpcError, req_id: Any) -> tuple[Any, dict[str, Any] | None]:
    """Return `(error_id, data)` without mutating the caller's `RpcError.data`."""
    if not isinstance(exc.data, dict):
        return req_id, None
    data = dict(exc.data)
    err_id = data.pop("id", req_id)
    return err_id, data


def to_jsonable(value: Any, _depth: int = 0) -> Any:
    """Convert Python / mathutils / Blinder values into JSON-safe structures."""
    if _depth > 16:
        return repr(value)

    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return str(value)
        return value
    if isinstance(value, (list, tuple)):
        return [to_jsonable(v, _depth + 1) for v in value]
    if isinstance(value, (set, frozenset)):
        return [to_jsonable(v, _depth + 1) for v in sorted(value, key=repr)]
    if isinstance(value, dict):
        return {str(k): to_jsonable(v, _depth + 1) for k, v in value.items()}
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")

    # mathutils Vector / Euler / Quaternion / Color / Matrix
    type_mod = getattr(type(value), "__module__", "")
    if type_mod == "mathutils":
        if hasattr(value, "row"):
            return [[to_jsonable(x, _depth + 1) for x in row] for row in value]
        try:
            return [to_jsonable(x, _depth + 1) for x in value]
        except TypeError:
            pass

    # Fallback for bpy_struct or custom objects
    if hasattr(value, "name") and hasattr(value, "bl_rna"):
        return {
            "__bpy_type__": value.bl_rna.identifier,
            "name": str(value.name),
        }

    return repr(value)


def parse_request_line(raw_line: str) -> tuple[Any, str, dict[str, Any], bool]:
    """Parse one newline-delimited JSON-RPC 2.0 request.

    Returns `(req_id, method, params, is_notification)`.
    Raises `RpcError` on malformed JSON or invalid request envelope.
    """
    try:
        payload = json.loads(raw_line)
    except json.JSONDecodeError as exc:
        raise RpcError(ERR_PARSE, f"Parse error: {exc.msg}", {"lineno": exc.lineno, "colno": exc.colno}) from exc

    if not isinstance(payload, dict):
        raise RpcError(ERR_INVALID_REQUEST, "JSON-RPC request must be an object")

    is_notification = "id" not in payload
    req_id = payload.get("id", None)
    if not is_notification and (isinstance(req_id, bool) or not (req_id is None or isinstance(req_id, (str, int)))):
        raise RpcError(ERR_INVALID_REQUEST, "Request 'id' must be a string, integer, or null")

    if payload.get("jsonrpc") != "2.0":
        raise RpcError(ERR_INVALID_REQUEST, "Field 'jsonrpc' must be '2.0'", {"id": req_id})

    method = payload.get("method")
    if not isinstance(method, str) or not method:
        raise RpcError(ERR_INVALID_REQUEST, "Field 'method' must be a non-empty string", {"id": req_id})

    params = payload.get("params", {})
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise RpcError(ERR_INVALID_PARAMS, "Field 'params' must be a JSON object", {"id": req_id})

    return req_id, method, params, is_notification


def format_result(req_id: Any, result: Any) -> str:
    body = {
        "jsonrpc": "2.0",
        "id": req_id,
        "result": to_jsonable(result),
    }
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False)


def format_error(req_id: Any, code: int, message: str, data: dict[str, Any] | None = None) -> str:
    err: dict[str, Any] = {"code": int(code), "message": str(message)}
    if data:
        err["data"] = to_jsonable(data)
    body = {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": err,
    }
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False)
