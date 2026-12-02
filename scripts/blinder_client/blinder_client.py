# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Zero-dependency Python client for a ``blinder -c serve`` JSON-RPC worker.

This module uses only the Python standard library. It does not import ``bpy`` and
is meant to run in external scripts, AI agents, pytest suites, and web backends.

Typical use::

    from blinder_client import BlinderClient

    with BlinderClient("/path/to/blinder", transport="stdio", timeout=120) as client:
        print(client.ping())
        client.compile_scene(spec)
        client.export_asset("out.glb", profile="gltf_glb", qa_strict=True)

Unix domain socket::

    with BlinderClient("/path/to/blinder", transport="unix", timeout=120) as client:
        print(client.info())

Attach to a worker that is already listening::

    with BlinderClient.connect_socket("/tmp/blinder.sock") as client:
        print(client.ping())
"""

from __future__ import annotations

import json
import os
import queue
import signal
import socket
import subprocess
import tempfile
import threading
import time
from typing import Any, TextIO


class BlinderClientError(Exception):
    """Structured failure returned by a Blinder worker or raised by the client transport."""

    def __init__(
        self,
        code: int,
        message: str,
        data: dict[str, Any] | None = None,
        reports: list[Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = int(code)
        self.message = str(message)
        self.data = data if isinstance(data, dict) else {}
        if reports is not None:
            self.reports = reports
        elif isinstance(self.data.get("reports"), list):
            self.reports = self.data["reports"]
        else:
            self.reports = []

    def __repr__(self) -> str:
        return f"BlinderClientError(code={self.code}, message={self.message!r})"


def _drop_none(values: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


class BlinderClient:
    """Launch or attach to ``blinder -c serve`` and call worker methods.

    Parameters
    ----------
    blinder_bin:
        Path to the ``blinder`` executable. Not used by :meth:`connect_socket`.
    transport:
        ``"stdio"`` (default) or ``"unix"``.
    timeout:
        Seconds to wait for process startup and for each RPC response.
    default_timeout:
        Value passed through as ``--default-timeout`` on the worker.
    max_objects:
        Value passed through as ``--max-objects`` on the worker.
    env:
        Extra environment variables merged on top of the current process environment.
    """

    def __init__(
        self,
        blinder_bin: str | None = None,
        transport: str = "stdio",
        timeout: float = 60.0,
        default_timeout: float = 30.0,
        max_objects: int = 5000,
        env: dict[str, str] | None = None,
    ) -> None:
        if transport not in ("stdio", "unix"):
            raise ValueError("transport must be 'stdio' or 'unix'")
        self.blinder_bin = blinder_bin
        self.transport = transport
        self.timeout = float(timeout)
        self.default_timeout = float(default_timeout)
        self.max_objects = int(max_objects)
        self.env = dict(env) if env else None

        self._proc: subprocess.Popen[str] | None = None
        self._owns_process = False
        self._connected = False
        self._closed = False
        self._shutdown_sent = False
        self._next_id = 0
        self._stdin: TextIO | None = None
        self._sock: socket.socket | None = None
        self._reader: TextIO | None = None
        self._writer: TextIO | None = None
        self._stdout_q: queue.Queue[str | None] | None = None
        self._stderr_lines: list[str] = []
        self._threads: list[threading.Thread] = []
        self._tempdir: str | None = None
        self._broken = False
        self._lock = threading.Lock()

    @classmethod
    def connect_socket(
        cls,
        socket_path: str,
        timeout: float = 60.0,
        default_timeout: float = 30.0,
    ) -> BlinderClient:
        """Attach to an already-running Unix domain socket worker. Does not launch Blinder."""
        client = cls(
            blinder_bin=None,
            transport="unix",
            timeout=timeout,
            default_timeout=default_timeout,
            max_objects=0,
        )
        client._connect_unix(socket_path)
        return client

    def __enter__(self) -> BlinderClient:
        if not self._connected:
            try:
                self._start()
            except BaseException:
                # __exit__ does not run when __enter__ fails. Reap a half-started
                # worker (and its socket directory) before the exception propagates.
                try:
                    self.close()
                except Exception:
                    pass
                raise
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        try:
            self.close()
        except Exception:
            pass

    @property
    def stderr_text(self) -> str:
        return "".join(self._stderr_lines)

    def close(self) -> None:
        """Send ``shutdown`` when this client launched the worker, then release I/O.

        Timeouts, EOF, and a failed launch mark the transport broken. In those cases
        the worker is signalled immediately instead of waiting on a response that
        will never arrive, and any private socket directory is removed.
        """
        if self._closed:
            return
        owns = self._owns_process
        connected = self._connected
        self._closed = True
        try:
            if owns and connected and not self._shutdown_sent and not self._broken:
                try:
                    self.call("shutdown", {}, timeout=min(self.timeout, 20.0))
                except Exception:
                    pass
        finally:
            try:
                self._close_io()
            finally:
                try:
                    self._reap_process(graceful=self._shutdown_sent)
                finally:
                    self._cleanup_tempdir()

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        """Send one JSON-RPC request and return its ``result``.

        Raises :class:`BlinderClientError` when the worker returns an error object.
        """
        if not isinstance(method, str) or not method:
            raise ValueError("method must be a non-empty string")
        with self._lock:
            if self._broken:
                raise BlinderClientError(-32000, "Blinder client transport is broken; close and reconnect")
            if not self._connected:
                raise BlinderClientError(-32000, "Blinder client is not connected")
            self._next_id += 1
            req_id = self._next_id
            payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                payload["params"] = params
            self._write_line(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))
            wait_s = self.timeout if timeout is None else float(timeout)
            try:
                line = self._read_line(wait_s)
            except BlinderClientError:
                self._broken = True
                raise
            if not line:
                self._broken = True
                raise BlinderClientError(
                    -32000,
                    f"No response for {method!r}",
                    {"stderr": self.stderr_text[-4000:]},
                )
            try:
                message = json.loads(line)
            except json.JSONDecodeError as exc:
                self._broken = True
                raise BlinderClientError(-32700, f"Response is not JSON: {exc}", {"line": line}) from exc
            if not isinstance(message, dict):
                self._broken = True
                raise BlinderClientError(-32600, "Response is not a JSON object", {"line": line})
            if message.get("id") != req_id:
                self._broken = True
                raise BlinderClientError(
                    -32600,
                    f"Mismatched JSON-RPC id {message.get('id')!r} != {req_id!r}",
                    {"response": message},
                )
            if "error" in message:
                err = message.get("error") or {}
                data = err.get("data") if isinstance(err, dict) else None
                code = int(err.get("code", -32603)) if isinstance(err, dict) else -32603
                text = str(err.get("message", "JSON-RPC error")) if isinstance(err, dict) else "JSON-RPC error"
                if method == "shutdown":
                    self._shutdown_sent = True
                raise BlinderClientError(code, text, data if isinstance(data, dict) else {})
            if method == "shutdown":
                self._shutdown_sent = True
            return message.get("result")

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Send a JSON-RPC notification (no ``id``, no response)."""
        if not isinstance(method, str) or not method:
            raise ValueError("method must be a non-empty string")
        with self._lock:
            if self._broken:
                raise BlinderClientError(-32000, "Blinder client transport is broken; close and reconnect")
            if not self._connected:
                raise BlinderClientError(-32000, "Blinder client is not connected")
            payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                payload["params"] = params
            self._write_line(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))

    def _rpc_timeout(self, timeout_s: float | None) -> float:
        if timeout_s is None:
            return self.timeout
        return max(self.timeout, float(timeout_s) + 5.0)

    def ping(self) -> dict[str, Any]:
        return self.call("ping")

    def info(self) -> dict[str, Any]:
        return self.call("info")

    def shutdown(self) -> dict[str, Any]:
        return self.call("shutdown")

    def exec(
        self,
        code: str,
        return_expr: str | None = None,
        namespace: str | None = None,
        rollback_on_error: bool = True,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        params = _drop_none(
            {
                "code": code,
                "return_expr": return_expr,
                "namespace": namespace,
                "rollback_on_error": rollback_on_error,
                "timeout_s": timeout_s,
            }
        )
        return self.call("exec", params, timeout=self._rpc_timeout(timeout_s))

    def scene_summary(self) -> dict[str, Any]:
        return self.call("scene.summary")

    def scene_inspect(self, name: str | None = None, **kwargs: Any) -> dict[str, Any]:
        params = _drop_none({"name": name, **kwargs})
        return self.call("scene.inspect", params)

    def scene_reset(self) -> dict[str, Any]:
        return self.call("scene.reset")

    def import_asset(self, filepath: str, **kwargs: Any) -> dict[str, Any]:
        return self.call("scene.import_asset", _drop_none({"filepath": filepath, **kwargs}))

    def compile_scene(self, spec: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        return self.call("scene_ir.compile", _drop_none({"spec": spec, **kwargs}), timeout=self._rpc_timeout(kwargs.get("timeout_s")))

    def extract_scene(self, **kwargs: Any) -> dict[str, Any]:
        return self.call("scene_ir.extract", _drop_none(kwargs))

    def save_scene(self, filepath: str, **kwargs: Any) -> dict[str, Any]:
        return self.call("scene_ir.save", _drop_none({"filepath": filepath, **kwargs}))

    def load_scene(self, filepath: str, **kwargs: Any) -> dict[str, Any]:
        return self.call("scene_ir.load", _drop_none({"filepath": filepath, **kwargs}), timeout=self._rpc_timeout(kwargs.get("timeout_s")))

    def patch_scene(self, patch: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        return self.call("scene_ir.patch", _drop_none({"patch": patch, **kwargs}), timeout=self._rpc_timeout(kwargs.get("timeout_s")))

    def checkpoint_create(self, name: str) -> dict[str, Any]:
        return self.call("checkpoint.create", {"name": name})

    def checkpoint_list(self) -> dict[str, Any]:
        return self.call("checkpoint.list")

    def checkpoint_restore(self, name: str) -> dict[str, Any]:
        return self.call("checkpoint.restore", {"name": name})

    def inspect_mesh(self, name: str, **kwargs: Any) -> dict[str, Any]:
        return self.call("inspect.mesh", _drop_none({"name": name, **kwargs}))

    def inspect_scene(self, **kwargs: Any) -> dict[str, Any]:
        return self.call("inspect.scene", _drop_none(kwargs))

    def qa_validate(self, **kwargs: Any) -> dict[str, Any]:
        return self.call("qa.validate", _drop_none(kwargs), timeout=self._rpc_timeout(kwargs.get("timeout_s")))

    def export_profiles(self, name: str | None = None) -> dict[str, Any]:
        return self.call("export.profiles", _drop_none({"name": name}))

    def export_asset(self, filepath: str, **kwargs: Any) -> dict[str, Any]:
        return self.call(
            "export.asset",
            _drop_none({"filepath": filepath, **kwargs}),
            timeout=self._rpc_timeout(kwargs.get("timeout_s")),
        )

    def spatial_intersections(self, **kwargs: Any) -> dict[str, Any]:
        return self.call("spatial.intersections", _drop_none(kwargs))

    def spatial_grounding(self, **kwargs: Any) -> dict[str, Any]:
        return self.call("spatial.grounding", _drop_none(kwargs))

    def spatial_snap_to_ground(self, targets: Any, **kwargs: Any) -> dict[str, Any]:
        return self.call("spatial.snap_to_ground", _drop_none({"targets": targets, **kwargs}))

    def spatial_place_on_top(self, target: str, support: str, **kwargs: Any) -> dict[str, Any]:
        return self.call("spatial.place_on_top", _drop_none({"target": target, "support": support, **kwargs}))

    def spatial_align(self, targets: Any, **kwargs: Any) -> dict[str, Any]:
        return self.call("spatial.align", _drop_none({"targets": targets, **kwargs}))

    def spatial_raycast(self, origin: Any, direction: Any, **kwargs: Any) -> dict[str, Any]:
        return self.call("spatial.raycast", _drop_none({"origin": origin, "direction": direction, **kwargs}))

    def build_shader(self, name: str, spec: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        return self.call("nodes.build_shader", _drop_none({"name": name, "spec": spec, **kwargs}))

    def create_material_preset(self, preset: str, **kwargs: Any) -> dict[str, Any]:
        return self.call("nodes.create_material_preset", _drop_none({"preset": preset, **kwargs}))

    def build_geometry_nodes(self, name: str, spec: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        return self.call("nodes.build_geometry", _drop_none({"name": name, "spec": spec, **kwargs}))

    def inspect_nodes(self, target: str, **kwargs: Any) -> dict[str, Any]:
        return self.call("nodes.inspect", _drop_none({"target": target, **kwargs}))

    def patch_nodes(self, target: str, patch: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        return self.call("nodes.patch", _drop_none({"target": target, "patch": patch, **kwargs}))

    def render_view(self, filepath: str, **kwargs: Any) -> dict[str, Any]:
        return self.call(
            "render.view",
            _drop_none({"filepath": filepath, **kwargs}),
            timeout=self._rpc_timeout(kwargs.get("timeout_s")),
        )

    def render_multiview(self, output_dir: str, **kwargs: Any) -> dict[str, Any]:
        return self.call(
            "render.multiview",
            _drop_none({"output_dir": output_dir, **kwargs}),
            timeout=self._rpc_timeout(kwargs.get("timeout_s")),
        )

    def render_turntable(self, output_dir: str, **kwargs: Any) -> dict[str, Any]:
        return self.call(
            "anim.render_turntable",
            _drop_none({"output_dir": output_dir, **kwargs}),
            timeout=self._rpc_timeout(kwargs.get("timeout_s")),
        )

    def lighting_presets(self) -> dict[str, Any]:
        return self.call("lighting.presets")

    def setup_lighting(self, preset: str = "studio_three_point", **kwargs: Any) -> dict[str, Any]:
        return self.call(
            "lighting.setup",
            _drop_none({"preset": preset, **kwargs}),
            timeout=self._rpc_timeout(kwargs.get("timeout_s")),
        )

    def clear_lighting(self, **kwargs: Any) -> dict[str, Any]:
        return self.call("lighting.clear", _drop_none(kwargs))

    def mesh_boolean(self, target: str, cutters: str | list[str], **kwargs: Any) -> dict[str, Any]:
        """Apply a DIFFERENCE, UNION, or INTERSECT boolean and bake it into ``target``."""
        return self.call(
            "boolean.apply",
            _drop_none({"target": target, "cutters": cutters, **kwargs}),
            timeout=self._rpc_timeout(kwargs.get("timeout_s")),
        )

    def generate_qa_report(self, output_html: str, **kwargs: Any) -> dict[str, Any]:
        """Ask the worker to write a self-contained HTML visual QA and lookdev report."""
        return self.call(
            "report.generate",
            _drop_none({"output_html": output_html, **kwargs}),
            timeout=self._rpc_timeout(kwargs.get("timeout_s")),
        )

    def set_keyframes(self, target: str, keyframes: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        return self.call("anim.set_keyframes", _drop_none({"target": target, "keyframes": keyframes, **kwargs}))

    def create_turntable(self, **kwargs: Any) -> dict[str, Any]:
        return self.call("anim.turntable", _drop_none(kwargs))

    def clear_animation(self, **kwargs: Any) -> dict[str, Any]:
        return self.call("anim.clear", _drop_none(kwargs))

    def create_armature(self, name: str, bones: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        return self.call("rig.create", _drop_none({"name": name, "bones": bones, **kwargs}))

    def bind_rigid(self, mesh: str, armature: str, bone: str, **kwargs: Any) -> dict[str, Any]:
        return self.call("rig.bind_rigid", _drop_none({"mesh": mesh, "armature": armature, "bone": bone, **kwargs}))

    def bind_skinned(self, mesh: str, armature: str, **kwargs: Any) -> dict[str, Any]:
        return self.call("rig.bind_skinned", _drop_none({"mesh": mesh, "armature": armature, **kwargs}))

    def set_pose(self, armature: str, poses: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        return self.call("rig.set_pose", _drop_none({"armature": armature, "poses": poses, **kwargs}))

    def reset_pose(self, armature: str, **kwargs: Any) -> dict[str, Any]:
        return self.call("rig.reset_pose", _drop_none({"armature": armature, **kwargs}))

    def inspect_rig(self, armature: str, **kwargs: Any) -> dict[str, Any]:
        return self.call("rig.inspect", _drop_none({"armature": armature, **kwargs}))

    def bake_material_to_pbr(self, target: str, output_dir: str, **kwargs: Any) -> dict[str, Any]:
        return self.call(
            "textures.bake_material",
            _drop_none({"target": target, "output_dir": output_dir, **kwargs}),
            timeout=self._rpc_timeout(kwargs.get("timeout_s")),
        )

    def bake_scene_materials(self, output_dir: str, **kwargs: Any) -> dict[str, Any]:
        return self.call(
            "textures.bake_scene",
            _drop_none({"output_dir": output_dir, **kwargs}),
            timeout=self._rpc_timeout(kwargs.get("timeout_s")),
        )

    def inspect_material_textures(self, target: str, **kwargs: Any) -> dict[str, Any]:
        return self.call("textures.inspect", _drop_none({"target": target, **kwargs}))

    def usd_inspect(self, filepath: str, **kwargs: Any) -> dict[str, Any]:
        return self.call("usd.inspect", _drop_none({"filepath": filepath, **kwargs}))

    def usd_compose(self, output_usda: str, sublayers: list[str], **kwargs: Any) -> dict[str, Any]:
        return self.call("usd.compose", _drop_none({"output_usda": output_usda, "sublayers": sublayers, **kwargs}))

    def usd_variant_set(
        self,
        output_usda: str,
        prim_path: str,
        variant_set_name: str,
        variants: dict[str, Any],
        **kwargs: Any,
    ) -> dict[str, Any]:
        params = _drop_none(
            {
                "output_usda": output_usda,
                "prim_path": prim_path,
                "variant_set_name": variant_set_name,
                "variants": variants,
                **kwargs,
            }
        )
        return self.call("usd.variant_set", params)

    def usd_material_override(
        self,
        output_usda: str,
        target_layer: str,
        bindings: list[dict[str, Any]],
        **kwargs: Any,
    ) -> dict[str, Any]:
        params = _drop_none(
            {
                "output_usda": output_usda,
                "target_layer": target_layer,
                "bindings": bindings,
                **kwargs,
            }
        )
        return self.call("usd.material_override", params)

    def cleanup_mesh(self, target: str, **kwargs: Any) -> dict[str, Any]:
        return self.call("optimize.cleanup", _drop_none({"target": target, **kwargs}))

    def decimate_mesh(self, target: str, **kwargs: Any) -> dict[str, Any]:
        return self.call(
            "optimize.decimate",
            _drop_none({"target": target, **kwargs}),
            timeout=self._rpc_timeout(kwargs.get("timeout_s")),
        )

    def remesh_voxel(self, target: str, **kwargs: Any) -> dict[str, Any]:
        return self.call(
            "optimize.remesh",
            _drop_none({"target": target, **kwargs}),
            timeout=self._rpc_timeout(kwargs.get("timeout_s")),
        )

    def generate_lod_chain(self, target: str, **kwargs: Any) -> dict[str, Any]:
        return self.call(
            "optimize.lod_chain",
            _drop_none({"target": target, **kwargs}),
            timeout=self._rpc_timeout(kwargs.get("timeout_s")),
        )

    def export_usd_lod_asset(self, target: str, output_dir: str, **kwargs: Any) -> dict[str, Any]:
        return self.call(
            "optimize.usd_lod",
            _drop_none({"target": target, "output_dir": output_dir, **kwargs}),
            timeout=self._rpc_timeout(kwargs.get("timeout_s")),
        )

    def _start(self) -> None:
        if not self.blinder_bin:
            raise BlinderClientError(-32000, "blinder_bin is required to launch a worker")
        if not os.path.isfile(self.blinder_bin):
            raise BlinderClientError(-32000, f"Blinder binary not found: {self.blinder_bin}")
        if self.transport == "stdio":
            self._start_stdio()
        else:
            self._start_unix()

    def _proc_env(self) -> dict[str, str]:
        merged = os.environ.copy()
        if self.env:
            merged.update(self.env)
        return merged

    def _spawn(self, args: list[str], *, pipe_stdin: bool, pipe_stdout: bool) -> None:
        assert self.blinder_bin is not None
        self._proc = subprocess.Popen(
            [self.blinder_bin, *args],
            stdin=subprocess.PIPE if pipe_stdin else subprocess.DEVNULL,
            stdout=subprocess.PIPE if pipe_stdout else subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=self._proc_env(),
            start_new_session=True,
        )
        self._owns_process = True
        if self._proc.stderr is not None:
            thread = threading.Thread(target=self._pump_stderr, args=(self._proc.stderr,), daemon=True)
            thread.start()
            self._threads.append(thread)

    def _pump_stderr(self, stream: TextIO) -> None:
        try:
            for line in stream:
                self._stderr_lines.append(line)
        except Exception:
            pass

    def _start_stdio(self) -> None:
        self._spawn(
            [
                "-c",
                "serve",
                "--transport",
                "stdio",
                "--default-timeout",
                str(self.default_timeout),
                "--max-objects",
                str(self.max_objects),
            ],
            pipe_stdin=True,
            pipe_stdout=True,
        )
        assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
        self._stdin = self._proc.stdin
        self._stdout_q = queue.Queue()

        def _pump_stdout() -> None:
            assert self._proc is not None and self._proc.stdout is not None and self._stdout_q is not None
            try:
                for line in self._proc.stdout:
                    self._stdout_q.put(line)
            finally:
                self._stdout_q.put(None)

        thread = threading.Thread(target=_pump_stdout, daemon=True)
        thread.start()
        self._threads.append(thread)
        self._connected = True

    def _start_unix(self) -> None:
        self._tempdir = tempfile.mkdtemp(prefix="blinder-sdk-")
        socket_path = os.path.join(self._tempdir, "blinder.sock")
        ready_file = os.path.join(self._tempdir, "ready.json")
        self._spawn(
            [
                "-c",
                "serve",
                "--socket",
                socket_path,
                "--ready-file",
                ready_file,
                "--default-timeout",
                str(self.default_timeout),
                "--max-objects",
                str(self.max_objects),
            ],
            pipe_stdin=False,
            pipe_stdout=False,
        )
        deadline = time.monotonic() + self.timeout
        ready_payload: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                raise BlinderClientError(
                    -32000,
                    f"Blinder unix worker exited before becoming ready (code {self._proc.returncode})",
                    {"stderr": self.stderr_text[-4000:]},
                )
            if os.path.isfile(ready_file):
                try:
                    with open(ready_file, "r", encoding="utf-8") as handle:
                        parsed = json.load(handle)
                    if isinstance(parsed, dict) and parsed.get("ready") is True:
                        ready_payload = parsed
                        break
                except (OSError, json.JSONDecodeError):
                    pass
            time.sleep(0.05)
        if ready_payload is None:
            raise BlinderClientError(
                -32000,
                "Timed out waiting for the Blinder unix worker ready file",
                {"stderr": self.stderr_text[-4000:], "socket": socket_path},
            )
        connect_path = ready_payload.get("socket_path") if isinstance(ready_payload.get("socket_path"), str) else socket_path
        self._connect_unix(connect_path)

    def _connect_unix(self, socket_path: str) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connected_ok = False
        try:
            deadline = time.monotonic() + self.timeout
            last_error: Exception | None = None
            while time.monotonic() < deadline:
                try:
                    sock.connect(socket_path)
                    connected_ok = True
                    break
                except OSError as exc:
                    last_error = exc
                    time.sleep(0.05)
            if not connected_ok:
                if last_error is None:
                    last_error = TimeoutError(f"timed out after {self.timeout:.1f}s")
                raise BlinderClientError(
                    -32000,
                    f"Could not connect to {socket_path}: {last_error}",
                ) from last_error
            self._sock = sock
            self._reader = sock.makefile("r", encoding="utf-8", newline="\n")
            self._writer = sock.makefile("w", encoding="utf-8", newline="\n", buffering=1)
            self._connected = True
        except Exception:
            if not connected_ok or not self._connected:
                self._reader = None
                self._writer = None
                try:
                    sock.close()
                except OSError:
                    pass
                if self._sock is sock:
                    self._sock = None
            raise

    def _write_line(self, line: str) -> None:
        try:
            if self.transport == "stdio":
                if self._stdin is None:
                    raise BlinderClientError(-32000, "stdio worker stdin is closed")
                self._stdin.write(line + "\n")
                self._stdin.flush()
                return
            if self._writer is None:
                raise BlinderClientError(-32000, "unix worker writer is closed")
            self._writer.write(line + "\n")
            self._writer.flush()
        except BlinderClientError:
            self._broken = True
            raise
        except OSError as exc:
            self._broken = True
            raise BlinderClientError(
                -32000,
                f"Failed to write request: {exc}",
                {"stderr": self.stderr_text[-4000:]},
            ) from exc

    def _read_line(self, timeout: float) -> str:
        if self.transport == "stdio":
            if self._stdout_q is None:
                raise BlinderClientError(-32000, "stdio worker stdout is closed")
            try:
                line = self._stdout_q.get(timeout=timeout)
            except queue.Empty as exc:
                raise BlinderClientError(
                    -32001,
                    f"Timed out after {timeout:.1f}s waiting for a worker response",
                    {"stderr": self.stderr_text[-4000:]},
                ) from exc
            if line is None:
                raise BlinderClientError(-32000, "Worker stdout closed", {"stderr": self.stderr_text[-4000:]})
            return line.strip()
        if self._sock is None or self._reader is None:
            raise BlinderClientError(-32000, "unix worker socket is closed")
        self._sock.settimeout(timeout)
        try:
            line = self._reader.readline()
        except (TimeoutError, socket.timeout) as exc:
            raise BlinderClientError(
                -32001,
                f"Timed out after {timeout:.1f}s waiting for a worker response",
                {"stderr": self.stderr_text[-4000:]},
            ) from exc
        except OSError as exc:
            raise BlinderClientError(
                -32000,
                f"Worker socket read failed: {exc}",
                {"stderr": self.stderr_text[-4000:]},
            ) from exc
        if line == "":
            raise BlinderClientError(-32000, "Worker socket closed", {"stderr": self.stderr_text[-4000:]})
        return line.strip()

    def _reap_process(self, *, graceful: bool) -> None:
        proc = self._proc
        if proc is None or not self._owns_process or proc.poll() is not None:
            return
        if graceful:
            try:
                proc.wait(timeout=15.0)
                return
            except subprocess.TimeoutExpired:
                pass
        self._signal_process(signal.SIGTERM)
        try:
            proc.wait(timeout=5.0)
            return
        except subprocess.TimeoutExpired:
            self._signal_process(signal.SIGKILL)
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                pass

    def _cleanup_tempdir(self) -> None:
        if self._tempdir and os.path.isdir(self._tempdir):
            try:
                for name in os.listdir(self._tempdir):
                    path = os.path.join(self._tempdir, name)
                    try:
                        if os.path.isdir(path) and not os.path.islink(path):
                            continue
                        os.unlink(path)
                    except OSError:
                        pass
                os.rmdir(self._tempdir)
            except OSError:
                pass
            self._tempdir = None

    def _close_io(self) -> None:
        self._connected = False
        for stream in (self._writer, self._reader, self._stdin):
            if stream is None:
                continue
            try:
                stream.close()
            except OSError:
                pass
        self._writer = None
        self._reader = None
        self._stdin = None
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _signal_process(self, sig: int) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            pass
        except PermissionError:
            try:
                proc.send_signal(sig)
            except OSError:
                pass
