# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""CLI entry point and fd-isolated stdio / Unix-socket transport for `blinder -c serve`."""

from __future__ import annotations

import argparse
import ctypes
import faulthandler
import json
import os
import signal
import socket
import stat
import sys
import traceback
from typing import TextIO

from .protocol import (
    ERR_INTERNAL,
    ERR_INVALID_REQUEST,
    PROTOCOL_VERSION,
    RpcError,
    format_error,
    format_result,
    parse_request_line,
)
from .worker import BlinderWorker, WorkerConfig, python_exec_enabled

DEFAULT_MAX_LINE_BYTES = 16 * 1024 * 1024  # 16 MiB per JSON-RPC frame


class _ShutdownSignal(BaseException):
    """Raised from SIGTERM/SIGINT handlers to interrupt blocking readline/accept cleanly."""


def _flush_c_stdout() -> None:
    """Flush Python and C stdio buffers before redirecting fd 1 so buffered bytes never leak."""
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    try:
        libc = ctypes.CDLL(None)
        fflush = libc.fflush
        fflush.argtypes = [ctypes.c_void_p]
        fflush.restype = ctypes.c_int
        fflush(None)
    except Exception:
        pass


def _fds_share_file(fd_a: int, fd_b: int) -> bool:
    try:
        sa = os.fstat(fd_a)
        sb = os.fstat(fd_b)
        return sa.st_dev == sb.st_dev and sa.st_ino == sb.st_ino
    except OSError:
        return False


def _isolate_stdio_protocol_stream() -> TextIO:
    """Duplicate fd 1 for exclusive JSON-RPC responses and route all other stdout writes away.

    Blinder's C/C++ code (`CLOG`, `printf`, Cycles, `WM_exit`) writes directly to fd 1 / `stdout`.
    Moving fd 1 -> fd 2 (or `/dev/null` if fd 1 and fd 2 share the same open file, e.g. `2>&1`)
    keeps the JSON-RPC protocol stream strictly framing-clean.
    """
    _flush_c_stdout()
    proto_fd = os.dup(1)
    if _fds_share_file(1, 2):
        devnull_fd = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull_fd, 1)
        finally:
            os.close(devnull_fd)
    else:
        os.dup2(2, 1)
    # Rebind Python's default sys.stdout onto stderr so stray prints outside exec never hit proto_fd.
    sys.stdout = sys.stderr
    return os.fdopen(proto_fd, "w", encoding="utf-8", buffering=1)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="blinder -c serve",
        description="Run Blinder as a persistent headless JSON-RPC 2.0 worker.",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "unix"),
        default=None,
        help="Transport mode: 'stdio' (default) or 'unix' (requires --socket).",
    )
    parser.add_argument(
        "--socket",
        dest="socket_path",
        default=None,
        help="Unix domain socket path (implies --transport unix).",
    )
    parser.add_argument(
        "--default-timeout",
        type=float,
        default=0.0,
        help="Default per-request wall-clock timeout in seconds (0 disables).",
    )
    parser.add_argument(
        "--max-rss-mb",
        type=float,
        default=0.0,
        help="Soft resident memory budget in MiB checked before/after exec (0 disables).",
    )
    parser.add_argument(
        "--max-objects",
        type=int,
        default=0,
        help="Soft maximum blinder.data.objects budget (0 disables).",
    )
    parser.add_argument(
        "--undo-steps",
        type=int,
        default=64,
        help="Maximum memfile undo checkpoint depth (default: 64).",
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        default=0,
        help="Exit cleanly after handling N requests (0 disables).",
    )
    parser.add_argument(
        "--max-line-bytes",
        type=int,
        default=DEFAULT_MAX_LINE_BYTES,
        help=f"Maximum JSON-RPC request frame size in bytes (default: {DEFAULT_MAX_LINE_BYTES}).",
    )
    parser.add_argument(
        "--ready-file",
        default=None,
        help="Write a JSON readiness payload to this path once the worker is accepting requests.",
    )
    parser.add_argument(
        "--no-python",
        action="store_true",
        help="Disable python.exec / blinder_run_python. Also disabled when BLINDER_NO_PYTHON is 1, true, yes, or on.",
    )
    return parser


def _write_ready_file(path: str, *, transport: str, socket_path: str | None) -> None:
    payload = {
        "ready": True,
        "pid": os.getpid(),
        "protocol_version": PROTOCOL_VERSION,
        "transport": transport,
        "socket_path": socket_path,
    }
    tmp_path = f"{path}.tmp.{os.getpid()}"
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(tmp_path, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    os.replace(tmp_path, path)


def _process_one_line(worker: BlinderWorker, raw_line: str) -> str | None:
    req_id = None
    is_notification = False
    try:
        req_id, method, params, is_notification = parse_request_line(raw_line)
        result = worker.dispatch(method, params)
        if is_notification:
            return None
        return format_result(req_id, result)
    except RpcError as exc:
        if is_notification:
            return None
        err_id = exc.data.pop("id", req_id) if isinstance(exc.data, dict) else req_id
        return format_error(err_id, exc.code, exc.message, exc.data)
    except Exception as exc:
        if is_notification:
            return None
        return format_error(
            req_id,
            ERR_INTERNAL,
            f"Internal worker error: {exc}",
            {"exception_type": type(exc).__name__, "traceback": traceback.format_exc()},
        )


def _serve_stream(
    worker: BlinderWorker,
    reader: TextIO,
    writer: TextIO,
    max_requests: int,
    max_line_bytes: int,
    handled_counter: list[int],
) -> None:
    while not worker.shutdown_requested:
        line = reader.readline(max_line_bytes + 1)
        if not line:
            break
        if len(line) > max_line_bytes and not line.endswith("\n"):
            # Discard the remainder of the oversized line until newline/EOF.
            while True:
                chunk = reader.readline(65536)
                if not chunk or chunk.endswith("\n"):
                    break
            handled_counter[0] += 1
            writer.write(
                format_error(
                    None,
                    ERR_INVALID_REQUEST,
                    f"Request frame exceeds max_line_bytes ({max_line_bytes})",
                )
                + "\n"
            )
            writer.flush()
            if max_requests > 0 and handled_counter[0] >= max_requests:
                worker.shutdown_requested = True
                break
            continue

        stripped = line.strip()
        if not stripped:
            continue

        handled_counter[0] += 1
        response = _process_one_line(worker, stripped)
        if response is not None:
            writer.write(response + "\n")
            writer.flush()
        if worker.shutdown_requested:
            break
        if max_requests > 0 and handled_counter[0] >= max_requests:
            worker.shutdown_requested = True
            break


def _prepare_unix_socket_path(socket_path: str) -> None:
    max_sun_path = 103 if sys.platform == "darwin" else 107
    if len(socket_path.encode("utf-8")) > max_sun_path:
        raise ValueError(
            f"Unix socket path exceeds platform sun_path limit ({max_sun_path} bytes): {socket_path!r}"
        )

    try:
        st = os.lstat(socket_path)
    except FileNotFoundError:
        return

    if not stat.S_ISSOCK(st.st_mode):
        raise RuntimeError(f"Refusing to overwrite non-socket path: {socket_path}")

    # Remove stale socket only if no listener accepts connections on it.
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.connect(socket_path)
    except OSError:
        os.unlink(socket_path)
    else:
        probe.close()
        raise RuntimeError(f"Socket path is already active: {socket_path}")


def _serve_unix_socket(
    worker: BlinderWorker,
    socket_path: str,
    max_requests: int,
    max_line_bytes: int,
    ready_file: str | None,
) -> None:
    _prepare_unix_socket_path(socket_path)

    parent = os.path.dirname(os.path.abspath(socket_path))
    if parent:
        os.makedirs(parent, exist_ok=True)

    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old_umask = os.umask(0o177)
    try:
        srv.bind(socket_path)
        os.chmod(socket_path, 0o600)
    finally:
        os.umask(old_umask)

    srv.listen(8)
    srv.settimeout(0.5)

    if ready_file:
        _write_ready_file(ready_file, transport="unix", socket_path=socket_path)

    handled_counter = [0]
    try:
        while not worker.shutdown_requested:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                if worker.shutdown_requested:
                    break
                raise

            with conn:
                conn.settimeout(None)
                reader = conn.makefile("r", encoding="utf-8", newline="\n")
                writer = conn.makefile("w", encoding="utf-8", buffering=1)
                try:
                    _serve_stream(
                        worker,
                        reader,
                        writer,
                        max_requests,
                        max_line_bytes,
                        handled_counter,
                    )
                except BrokenPipeError:
                    pass
                finally:
                    try:
                        writer.close()
                    except OSError:
                        pass
                    try:
                        reader.close()
                    except OSError:
                        pass
    finally:
        srv.close()
        try:
            st = os.lstat(socket_path)
            if stat.S_ISSOCK(st.st_mode):
                os.unlink(socket_path)
        except OSError:
            pass


def serve_main(argv: list[str]) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    transport = args.transport
    if args.socket_path:
        if transport == "stdio":
            parser.error("--socket cannot be combined with --transport stdio")
        transport = "unix"
    elif transport is None:
        transport = "stdio"
    elif transport == "unix":
        parser.error("--transport unix requires --socket PATH")

    # Emit fatal C/C++ fault backtraces to stderr (never touching the stdio JSON-RPC fd).
    try:
        faulthandler.enable(file=sys.stderr, all_threads=False)
    except Exception:
        pass

    proto_out: TextIO | None = None
    if transport == "stdio":
        proto_out = _isolate_stdio_protocol_stream()

    config = WorkerConfig(
        default_timeout_s=args.default_timeout,
        max_rss_mb=args.max_rss_mb,
        max_objects=args.max_objects,
        undo_steps=args.undo_steps,
        transport=transport,
        python_enabled=python_exec_enabled(cli_disabled=bool(args.no_python)),
    )
    worker = BlinderWorker(config)

    def _handle_stop_signal(_signum, _frame):
        worker.shutdown_requested = True
        raise _ShutdownSignal()

    prev_sigterm = signal.signal(signal.SIGTERM, _handle_stop_signal)
    prev_sigint = signal.signal(signal.SIGINT, _handle_stop_signal)

    try:
        if transport == "stdio":
            assert proto_out is not None
            if args.ready_file:
                _write_ready_file(args.ready_file, transport="stdio", socket_path=None)
            _serve_stream(
                worker,
                sys.stdin,
                proto_out,
                args.max_requests,
                args.max_line_bytes,
                [0],
            )
        else:
            _serve_unix_socket(
                worker,
                args.socket_path,
                args.max_requests,
                args.max_line_bytes,
                args.ready_file,
            )
    except (_ShutdownSignal, KeyboardInterrupt):
        pass
    finally:
        signal.signal(signal.SIGTERM, prev_sigterm)
        signal.signal(signal.SIGINT, prev_sigint)
        worker.close()
        if proto_out is not None:
            try:
                proto_out.flush()
                proto_out.close()
            except OSError:
                pass

    return 0
