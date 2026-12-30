# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Stateful headless worker engine for `blinder -c serve`."""

from __future__ import annotations

import contextlib
import io
import os
import re
import resource
import signal
import sys
import threading
import time
import traceback
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

import _bpy
import blinder

from . import production
from .protocol import (
    ERR_BUDGET_EXCEEDED,
    ERR_CHECKPOINT,
    ERR_EXECUTION,
    ERR_INVALID_PARAMS,
    ERR_INVALID_REQUEST,
    ERR_METHOD_NOT_FOUND,
    ERR_OPERATOR,
    ERR_TIMEOUT,
    ERR_VALIDATION,
    PROTOCOL_VERSION,
    RpcError,
    to_jsonable,
)

BASELINE_CHECKPOINT_NAME = "__blinder_initial__"
# Startup enables timestamps, then pads the identifier: `00:01.234  io.materialx  | WARNING ...`.
_IO_LOG_LINE = re.compile(r"(io\.(?:materialx|usd)\S*)\s+\|\s*(WARNING|ERROR|FATAL)\s+(.*)$")


def _io_log_reports(text: str) -> list[dict[str, Any]]:
    """Turn MaterialX and USD CLOG lines into the same dicts as operator reports.

    CLOG writes with `write()` on fd 1. The stdio server then points fd 1 at stderr,
    so the ReportList capture never sees those lines.
    """
    reports: list[dict[str, Any]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = _IO_LOG_LINE.search(line)
        if match:
            reports.append(
                {
                    "type": match.group(2),
                    "message": match.group(3).strip(),
                    "source": match.group(1),
                    "session_uid": 0,
                }
            )
            continue
        level_match = re.search(r"(?:^|\|\s*)(WARNING|ERROR|CRITICAL|FATAL)\s*:?\s+(.*)$", line)
        if level_match and level_match.group(2).strip():
            reports.append(
                {
                    "type": level_match.group(1),
                    "message": level_match.group(2).strip(),
                    "source": "export",
                    "session_uid": 0,
                }
            )
            continue
        if "io.materialx" in line or (line.startswith("io.usd") or " io.usd" in line):
            source = "io.materialx" if "io.materialx" in line else "io.usd"
            level = "WARNING" if "WARNING" in line or "Unsupported" in line else "INFO"
            reports.append(
                {"type": level, "message": line, "source": source, "session_uid": 0}
            )
    return reports


def _call_capturing_stderr(fn):
    """Run `fn` while fd 1 and fd 2 are a pipe, then restore them and return `(result, text)`.

    CLOG stores fd 1. `blinder -c mcp` then points that fd at the original stderr.
    Replacing only one of the two descriptors drops the lines, so both are captured.
    """
    read_fd, write_fd = os.pipe()
    saved_out = os.dup(1)
    saved_err = os.dup(2)
    os.dup2(write_fd, 1)
    os.dup2(write_fd, 2)
    os.close(write_fd)
    captured = bytearray()

    def _read() -> None:
        while True:
            try:
                chunk = os.read(read_fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            captured.extend(chunk)

    reader = threading.Thread(target=_read, daemon=True)
    reader.start()
    try:
        result = fn()
    finally:
        os.dup2(saved_out, 1)
        os.dup2(saved_err, 2)
        os.close(saved_out)
        os.close(saved_err)
        reader.join(timeout=2.0)
        os.close(read_fd)
        if captured:
            os.write(2, captured)
    return result, captured.decode("utf-8", errors="replace")


class RequestTimeoutError(BaseException):
    """Raised via SIGALRM when a single worker request exceeds its wall-clock timeout.

    Inherits from BaseException so user `except Exception:` blocks inside `exec` cannot swallow it.
    """


_deadline = ContextVar("blinder_request_deadline", default=None)
_active_worker = None


def set_active_worker(worker) -> None:
    global _active_worker
    _active_worker = worker


def request_cancelled() -> bool:
    worker = _active_worker
    return bool(worker is not None and worker.request_cancelled())


def check_request_timeout() -> None:
    """Native callbacks may turn a SIGALRM exception into an operator report."""
    deadline = _deadline.get()
    if deadline is not None and time.monotonic() >= deadline[0]:
        raise RequestTimeoutError(f"Request timed out after {deadline[1]:.3f}s")


def python_exec_enabled(*, cli_disabled: bool) -> bool:
    """Python execution is on unless `--no-python` or `BLINDER_NO_PYTHON` turns it off."""
    raw = os.environ.get("BLINDER_NO_PYTHON", "")
    env_disabled = raw.strip().lower() in {"1", "true", "yes", "on"}
    return not cli_disabled and not env_disabled


@dataclass
class WorkerConfig:
    default_timeout_s: float = 0.0
    max_rss_mb: float = 0.0
    max_objects: int = 0
    undo_steps: int = 64
    transport: str = "stdio"
    python_enabled: bool = True


def get_process_rss_mb() -> float:
    """Return current resident set size in MiB (Linux /proc/self/statm with POSIX fallback)."""
    try:
        with open("/proc/self/statm", "r", encoding="ascii") as fh:
            parts = fh.read().split()
        if len(parts) >= 2:
            rss_pages = int(parts[1])
            page_size = os.sysconf("SC_PAGE_SIZE")
            return round((rss_pages * page_size) / (1024.0 * 1024.0), 2)
    except OSError:
        pass

    # Fallback (macOS ru_maxrss is in bytes; Linux is in KiB).
    maxrss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return round(maxrss / (1024.0 * 1024.0), 2)
    return round(maxrss / 1024.0, 2)


class BlinderWorker:
    """Persistent single-threaded Blinder/Blinder worker handling JSON-RPC 2.0 requests."""

    def __init__(self, config: WorkerConfig) -> None:
        from .providers import ProviderPool

        self.providers = ProviderPool()
        self.config = config
        self.started_at = time.monotonic()
        self.request_count = 0
        self.shutdown_requested = False
        self._internal_tx_counter = 0
        self._checkpoint_side_states: list[dict[str, Any]] = []
        self.cancel_check = None
        set_active_worker(self)
        self.note_provider_job = None
        self.reports_truncated = False

        # Configure undo stack capacity and establish clean baseline checkpoint.
        if config.undo_steps > 0:
            blinder.context.preferences.edit.undo_steps = min(max(config.undo_steps, 4), 256)
        self._ensure_baseline_checkpoint()
        self._record_checkpoint_side_state()

        # Enable structured C++ ReportList capture and drain any startup noise.
        self._set_report_capture(True)
        self._drain_reports()

    def close(self) -> None:
        self.providers.close()
        self._set_report_capture(False)

    @staticmethod
    def _set_report_capture(enabled: bool) -> None:
        fn = getattr(_bpy, "_blinder_report_capture_set", None)
        if fn is not None:
            fn(bool(enabled))

    @staticmethod
    def _reports_were_truncated(reports: list[dict[str, Any]]) -> bool:
        for report in reports:
            if not isinstance(report, dict):
                continue
            if report.get("source") == "blinder.report_capture" and "limit reached" in str(
                report.get("message", "")
            ):
                return True
        return False

    def _drain_reports(self) -> list[dict[str, Any]]:
        fn = getattr(_bpy, "_blinder_report_capture_drain", None)
        if fn is not None:
            reports = list(fn())
        else:
            # Fallback if C++ hook is absent (e.g. non-patched build): read WM reports only.
            wm = blinder.context.window_manager
            if wm is None:
                reports = []
            else:
                reports = [
                    {
                        "type": str(r.type),
                        "message": str(r.message),
                        "source": "wm",
                        "session_uid": int(r.session_uid),
                    }
                    for r in wm.reports
                ]
        # C++ capture truncates at 4096 reports and appends a warning. Surface that
        # as truncated: true without requiring a native rebuild.
        if self._reports_were_truncated(reports):
            self.reports_truncated = True
        return reports

    def request_cancelled(self) -> bool:
        check = self.cancel_check
        return bool(check()) if callable(check) else False

    def _raise_if_cancelled(self) -> None:
        if self.request_cancelled():
            raise RpcError(ERR_INVALID_REQUEST, "Request was cancelled", {"cancelled": True})

    def _attach_truncated_flag(self, payload: Any) -> Any:
        if not self.reports_truncated:
            return payload
        if isinstance(payload, dict):
            attached = dict(payload)
            attached["truncated"] = True
            return attached
        return payload

    def _ensure_baseline_checkpoint(self) -> None:
        import blinder
        wm = blinder.context.window_manager
        if wm is None:
            return
        if wm.undo_stack is None or len(wm.undo_stack.steps) == 0:
            blinder.ops.ed.undo_push(message=BASELINE_CHECKPOINT_NAME)

    def _ensure_object_mode_for_checkpoint(self) -> None:
        import blinder
        obj = getattr(blinder.context, "active_object", None)
        if obj is not None and obj.mode != "OBJECT":
            try:
                blinder.ops.object.mode_set(mode="OBJECT")
            except Exception as exc:
                raise RpcError(
                    ERR_CHECKPOINT,
                    f"Cannot create/restore memfile checkpoint while object {obj.name!r} is in {obj.mode} mode: {exc}",
                ) from exc

    def _checkpoint_steps_info(self) -> dict[str, Any]:
        wm = blinder.context.window_manager
        stack = wm.undo_stack if wm is not None else None
        if stack is None:
            return {"active_index": -1, "steps": []}
        active_idx = int(stack.active_index)
        steps = [
            {
                "index": idx,
                "name": step.name,
                "type": step.type,
                "active": idx == active_idx,
            }
            for idx, step in enumerate(stack.steps)
        ]
        return {"active_index": active_idx, "steps": steps}

    def _capture_side_state(self) -> dict[str, Any]:
        from .solid import snapshot as solid_snapshot
        from . import render as blinder_render

        return {
            "solid": solid_snapshot(),
            "references": {key: dict(value) for key, value in blinder_render._REFERENCES.items()},
        }

    def _apply_side_state(self, state: dict[str, Any] | None) -> None:
        from .solid import restore as solid_restore
        from . import render as blinder_render

        if not isinstance(state, dict):
            solid_restore({"solids": {}, "sketches": {}, "mates": []})
            blinder_render.clear_references()
            return
        solid_restore(state.get("solid") or {"solids": {}, "sketches": {}, "mates": []})
        blinder_render._REFERENCES.clear()
        stored = state.get("references") or {}
        if isinstance(stored, dict):
            for key, value in stored.items():
                if isinstance(value, dict):
                    blinder_render._REFERENCES[key] = dict(value)

    def _truncate_side_states_to_active(self) -> None:
        info = self._checkpoint_steps_info()
        active = info["active_index"]
        if active < 0:
            self._checkpoint_side_states = []
            return
        self._checkpoint_side_states = self._checkpoint_side_states[: active + 1]

    def _record_checkpoint_side_state(self) -> None:
        """Snapshot solids and references onto the undo step that is now active.

        A new ``undo_push`` drops redo steps, so the side-state list is first
        trimmed to the previously active index. If the undo limit then evicts
        the oldest steps, the same prefix is dropped here.
        """
        info = self._checkpoint_steps_info()
        steps = info["steps"]
        active = info["active_index"]
        captured = self._capture_side_state()
        if not steps or active < 0:
            self._checkpoint_side_states = [captured]
            return
        expected = len(self._checkpoint_side_states) + 1
        if expected > len(steps):
            drop = expected - len(steps)
            self._checkpoint_side_states = self._checkpoint_side_states[drop:]
        while len(self._checkpoint_side_states) < active:
            filler = self._checkpoint_side_states[-1] if self._checkpoint_side_states else captured
            self._checkpoint_side_states.append(filler)
        if len(self._checkpoint_side_states) > active:
            self._checkpoint_side_states = self._checkpoint_side_states[:active]
        self._checkpoint_side_states.append(captured)
        if len(self._checkpoint_side_states) > len(steps):
            self._checkpoint_side_states = self._checkpoint_side_states[-len(steps) :]
        while len(self._checkpoint_side_states) < len(steps):
            self._checkpoint_side_states.insert(0, self._checkpoint_side_states[0] if self._checkpoint_side_states else captured)

    def _restore_checkpoint_side_state(self, active_index: int) -> None:
        if 0 <= active_index < len(self._checkpoint_side_states):
            self._apply_side_state(self._checkpoint_side_states[active_index])
            return
        self._apply_side_state(None)

    def _create_checkpoint(self, name: str) -> dict[str, Any]:
        import blinder
        if not name or not isinstance(name, str):
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty string")
        if len(name.encode("utf-8")) > 63:
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be at most 63 UTF-8 bytes for UndoStep.name")
        self._ensure_object_mode_for_checkpoint()
        self._truncate_side_states_to_active()
        res = blinder.ops.ed.undo_push(message=name)
        if "FINISHED" not in res:
            raise RpcError(ERR_CHECKPOINT, f"undo_push did not finish: {sorted(res)}")
        self._record_checkpoint_side_state()
        info = self._checkpoint_steps_info()
        return {
            "name": name,
            "index": info["active_index"],
            "total_steps": len(info["steps"]),
        }

    def _restore_checkpoint(self, *, name: str | None = None, index: int | None = None) -> dict[str, Any]:
        import blinder
        if index is None and name is None:
            raise RpcError(ERR_INVALID_PARAMS, "Provide either 'name' or 'index'")

        # Always leave Edit mode BEFORE inspecting undo indices, because mode_set pushes
        # an undo step and may shift/evict steps under U.undosteps.
        self._ensure_object_mode_for_checkpoint()

        info = self._checkpoint_steps_info()
        steps = info["steps"]
        if not steps:
            raise RpcError(ERR_CHECKPOINT, "No checkpoints exist on undo stack")

        target_index: int | None = None
        if index is not None:
            if not isinstance(index, int) or isinstance(index, bool) or index < 0 or index >= len(steps):
                raise RpcError(ERR_CHECKPOINT, f"Checkpoint index {index!r} out of range [0..{len(steps) - 1}]")
            target_index = index
        else:
            # Match from the end so the most recent checkpoint with `name` wins.
            for step in reversed(steps):
                if step["name"] == name:
                    target_index = step["index"]
                    break
            if target_index is None:
                raise RpcError(ERR_CHECKPOINT, f"Checkpoint {name!r} not found")

        active_index = info["active_index"]
        target_name = steps[target_index]["name"]

        if target_index <= active_index:
            # Snapshot any uncommitted Python mutations (e.g. `blinder.data` edits made via `exec`
            # without an explicit `undo_push`) onto the undo stack first. This ensures:
            # 1. Restoring to the currently active checkpoint (`target_index == active_index`)
            #    still discards uncommitted Python edits instead of being a no-op.
            # 2. Blinder's incremental `memfile_undo` decoder sees every ID mutated since
            #    `active_index` and restores them cleanly from `target_index`.
            self._truncate_side_states_to_active()
            push_res = blinder.ops.ed.undo_push(message="__blinder_pre_restore__")
            if "FINISHED" not in push_res:
                raise RpcError(ERR_CHECKPOINT, f"pre-restore undo_push failed: {sorted(push_res)}")
            self._record_checkpoint_side_state()
            pushed_info = self._checkpoint_steps_info()
            pushed_steps = pushed_info["steps"]
            evicted = (active_index + 2) - len(pushed_steps)
            adjusted_target = target_index - max(evicted, 0)
            if (
                adjusted_target < 0
                or adjusted_target >= len(pushed_steps)
                or pushed_steps[adjusted_target]["name"] != target_name
            ):
                raise RpcError(
                    ERR_CHECKPOINT,
                    f"Checkpoint {target_name!r} was evicted by undo_steps limit during restore",
                )
            res = blinder.ops.ed.undo_history(item=adjusted_target)
            if "FINISHED" not in res:
                raise RpcError(ERR_CHECKPOINT, f"undo_history(item={adjusted_target}) failed: {sorted(res)}")
        else:
            res = blinder.ops.ed.undo_history(item=target_index)
            if "FINISHED" not in res:
                raise RpcError(ERR_CHECKPOINT, f"undo_history(item={target_index}) failed: {sorted(res)}")

        updated = self._checkpoint_steps_info()
        self._restore_checkpoint_side_state(updated["active_index"])
        restored_step = updated["steps"][updated["active_index"]]
        return {
            "restored": restored_step,
            "active_index": updated["active_index"],
            "total_steps": len(updated["steps"]),
        }

    def _rebaseline_checkpoint_side_state(self, *, clear_references: bool = False) -> None:
        """Rebuild solids/reference snapshots after a scene-clearing load or reset.

        ``clear_scene`` drops CAD solids, but render references and the
        checkpoint side-state list otherwise keep the pre-load maps. A later
        ``checkpoint.restore`` would then put those stale solids and references
        back onto the loaded scene.
        """
        import blinder
        from . import render as blinder_render

        if clear_references:
            blinder_render.clear_references()
        if self.config.undo_steps > 0:
            blinder.context.preferences.edit.undo_steps = min(max(self.config.undo_steps, 4), 256)
        self._ensure_object_mode_for_checkpoint()
        self._checkpoint_side_states = []
        blinder.ops.ed.undo_push(message=BASELINE_CHECKPOINT_NAME)
        self._record_checkpoint_side_state()

    def _reset_scene(self) -> dict[str, Any]:
        # Full factory reset to a clean empty scene and fresh baseline checkpoint.
        import blinder
        blinder.ops.wm.read_factory_settings(use_empty=True)
        from .solid import clear as clear_solids
        from . import render as blinder_render

        clear_solids()
        blinder_render.clear_references()
        self._rebaseline_checkpoint_side_state()
        return {
            "reset": True,
            "scene": self._scene_summary(),
            "checkpoints": self._checkpoint_steps_info(),
        }

    def _check_budgets(self, stage: str) -> None:
        if self.config.max_rss_mb > 0:
            rss_mb = get_process_rss_mb()
            if rss_mb > self.config.max_rss_mb:
                raise RpcError(
                    ERR_BUDGET_EXCEEDED,
                    f"RSS memory budget exceeded ({stage}): {rss_mb:.2f} MiB > {self.config.max_rss_mb:.2f} MiB",
                    {"budget": "rss_mb", "current": rss_mb, "limit": self.config.max_rss_mb, "stage": stage},
                )
        if self.config.max_objects > 0:
            obj_count = len(blinder.data.objects)
            if obj_count > self.config.max_objects:
                raise RpcError(
                    ERR_BUDGET_EXCEEDED,
                    f"Object count budget exceeded ({stage}): {obj_count} > {self.config.max_objects}",
                    {"budget": "objects", "current": obj_count, "limit": self.config.max_objects, "stage": stage},
                )

    @staticmethod
    def _scene_summary() -> dict[str, Any]:
        scene = blinder.context.scene
        from . import api as api_mod

        objects = []
        for obj in blinder.data.objects:
            if bool(obj.get(api_mod.INTERNAL_PROP)):
                continue
            entry: dict[str, Any] = {
                "name": obj.name,
                "type": obj.type,
                "location": [round(float(v), 6) for v in obj.location],
                "rotation_euler": [round(float(v), 6) for v in obj.rotation_euler],
                "scale": [round(float(v), 6) for v in obj.scale],
            }
            if obj.type == "MESH" and obj.data is not None:
                entry["vertices"] = len(obj.data.vertices)
                entry["polygons"] = len(obj.data.polygons)
                try:
                    counts = api_mod.evaluated_mesh_counts(obj)
                    entry["evaluated_vertices"] = counts["vertices"]
                    entry["evaluated_polygons"] = counts["polygons"]
                except Exception:
                    entry["evaluated_vertices"] = entry["vertices"]
                    entry["evaluated_polygons"] = entry["polygons"]
            objects.append(entry)

        return {
            "scene_name": scene.name if scene is not None else None,
            "render_engine": scene.render.engine if scene is not None else None,
            "frame_current": int(scene.frame_current) if scene is not None else None,
            "object_count": len(objects),
            "mesh_count": len(blinder.data.meshes),
            "material_count": len(blinder.data.materials),
            "camera_count": len(blinder.data.cameras),
            "light_count": len(blinder.data.lights),
            "collection_count": len(blinder.data.collections),
            "objects": objects,
        }

    @contextlib.contextmanager
    def _timeout_guard(self, timeout_s: float):
        if timeout_s <= 0 or not hasattr(signal, "SIGALRM"):
            yield
            return

        def _on_alarm(_signum, _frame):
            raise RequestTimeoutError(f"Request timed out after {timeout_s:.3f}s")

        prev_handler = signal.signal(signal.SIGALRM, _on_alarm)
        token = _deadline.set((time.monotonic() + timeout_s, timeout_s))
        try:
            signal.setitimer(signal.ITIMER_REAL, timeout_s)
            yield
            check_request_timeout()
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0.0)
            _deadline.reset(token)
            signal.signal(signal.SIGALRM, prev_handler)

    def _effective_timeout(self, params: dict[str, Any]) -> float:
        raw = params.get("timeout_s", self.config.default_timeout_s)
        if raw is None:
            return 0.0
        if not isinstance(raw, (int, float)) or raw < 0:
            raise RpcError(ERR_INVALID_PARAMS, "'timeout_s' must be a non-negative number")
        return float(raw)

    def _handle_ping(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "pong": True,
            "protocol_version": PROTOCOL_VERSION,
            "blinder_version": blinder.app.version_string,
            "pid": os.getpid(),
            "uptime_s": round(time.monotonic() - self.started_at, 4),
            "request_count": self.request_count,
        }

    def _handle_info(self, _params: dict[str, Any]) -> dict[str, Any]:
        bo = blinder.app.build_options
        try:
            import _cycles  # type: ignore[import-not-found]
            with_embree = bool(getattr(_cycles, "with_embree", False))
            with_oidn = bool(getattr(_cycles, "with_openimagedenoise", False))
        except Exception:
            with_embree = False
            with_oidn = False
        try:
            import MaterialX  # type: ignore[import-not-found]  # noqa: F401
            with_materialx = True
        except Exception:
            with_materialx = False
        try:
            import io_scene_gltf2  # type: ignore[import-not-found]
            with_draco = bool(io_scene_gltf2.is_draco_available())
        except Exception:
            with_draco = False
        return {
            "protocol_version": PROTOCOL_VERSION,
            "blinder_version": blinder.app.version_string,
            "version_tuple": list(blinder.app.version),
            "pid": os.getpid(),
            "transport": self.config.transport,
            "background": bool(blinder.app.background),
            "factory_startup": bool(blinder.app.factory_startup),
            "online_access": bool(blinder.app.online_access),
            "build_options": {
                "headless": bool(bo.headless),
                "blinder_agent": bool(bo.blinder_agent),
                "cycles": bool(bo.cycles),
                "embree": with_embree,
                "openimagedenoise": with_oidn,
                "opensubdiv": bool(getattr(bo, "opensubdiv", False)),
                "io_wavefront_obj": bool(bo.io_wavefront_obj),
                "io_stl": bool(bo.io_stl),
                "io_ply": bool(bo.io_ply),
                "io_fbx": bool(bo.io_fbx),
                "usd": bool(bo.usd),
                "materialx": with_materialx,
                "draco": with_draco,
            },
            "memory_rss_mb": get_process_rss_mb(),
            "limits": {
                "default_timeout_s": self.config.default_timeout_s,
                "max_rss_mb": self.config.max_rss_mb,
                "max_objects": self.config.max_objects,
                "undo_steps": self.config.undo_steps,
            },
            "scene": self._scene_summary(),
            "checkpoints": self._checkpoint_steps_info(),
            "weft_runtime": self._weft_runtime(),
            "solid_kernel": self._solid_kernel(),
        }

    def _solid_kernel(self) -> dict[str, Any]:
        try:
            from .solid.kernel import kernel_info

            return kernel_info()
        except Exception as exc:
            return {
                "available": False,
                "backend": "nanocct",
                "nanocct_version": None,
                "occt_version": None,
                "error": str(exc),
            }

    def _weft_runtime(self) -> dict[str, Any]:
        try:
            from .weft.semantic import runtime_status

            return runtime_status()
        except Exception as exc:
            return {
                "onnx_available": False,
                "torch_available": False,
                "available_dino_tiers": ["off"],
                "default_backend": "weft",
                "default_dino_tier": "off",
                "error": str(exc),
            }

    def _handle_op_call(self, params: dict[str, Any]) -> dict[str, Any]:
        import blinder
        operator = params.get("operator")
        if not isinstance(operator, str) or "." not in operator:
            raise RpcError(ERR_INVALID_PARAMS, "'operator' must be in '<category>.<name>' format")

        cat_name, op_name = operator.split(".", 1)
        kwargs = params.get("kwargs", {})
        if kwargs is None:
            kwargs = {}
        if not isinstance(kwargs, dict):
            raise RpcError(ERR_INVALID_PARAMS, "'kwargs' must be an object")

        exec_context = params.get("context", "EXEC_DEFAULT")
        if not isinstance(exec_context, str):
            raise RpcError(ERR_INVALID_PARAMS, "'context' must be a string")

        rollback_on_error = bool(params.get("rollback_on_error", False))
        timeout_s = self._effective_timeout(params)
        self._check_budgets("pre_op")

        category = getattr(blinder.ops, cat_name, None)
        if category is None:
            raise RpcError(ERR_OPERATOR, f"Unknown operator category: {cat_name!r}")
        op_fn = getattr(category, op_name, None)
        if op_fn is None:
            raise RpcError(ERR_OPERATOR, f"Unknown operator: {operator!r}")

        tx_checkpoint: str | None = None
        if rollback_on_error:
            self._internal_tx_counter += 1
            tx_checkpoint = f"__blinder_tx_{self._internal_tx_counter}"
            self._create_checkpoint(tx_checkpoint)

        self._drain_reports()
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        start = time.monotonic()

        try:
            with (
                contextlib.redirect_stdout(stdout_buf),
                contextlib.redirect_stderr(stderr_buf),
                self._timeout_guard(timeout_s),
            ):
                status = op_fn(exec_context, **kwargs)
        except RequestTimeoutError as exc:
            duration_ms = round((time.monotonic() - start) * 1000.0, 3)
            reports = self._drain_reports()
            rolled_back = False
            if tx_checkpoint is not None:
                try:
                    self._restore_checkpoint(name=tx_checkpoint)
                    rolled_back = True
                except Exception:
                    rolled_back = False
            raise RpcError(
                ERR_TIMEOUT,
                str(exc),
                {"reports": reports, "duration_ms": duration_ms, "rolled_back": rolled_back},
            ) from exc
        except Exception as exc:
            duration_ms = round((time.monotonic() - start) * 1000.0, 3)
            reports = self._drain_reports()
            rolled_back = False
            if tx_checkpoint is not None:
                try:
                    self._restore_checkpoint(name=tx_checkpoint)
                    rolled_back = True
                except Exception:
                    rolled_back = False
            raise RpcError(
                ERR_OPERATOR,
                f"Operator {operator!r} failed: {exc}",
                {
                    "exception_type": type(exc).__name__,
                    "reports": reports,
                    "stdout": stdout_buf.getvalue(),
                    "stderr": stderr_buf.getvalue(),
                    "duration_ms": duration_ms,
                    "rolled_back": rolled_back,
                },
            ) from exc

        duration_ms = round((time.monotonic() - start) * 1000.0, 3)
        reports = self._drain_reports()
        return {
            "operator": operator,
            "status": sorted(status) if isinstance(status, (set, frozenset)) else to_jsonable(status),
            "reports": reports,
            "stdout": stdout_buf.getvalue(),
            "stderr": stderr_buf.getvalue(),
            "duration_ms": duration_ms,
        }

    def _handle_checkpoint_create(self, params: dict[str, Any]) -> dict[str, Any]:
        return self._create_checkpoint(params.get("name"))

    def _handle_checkpoint_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return self._checkpoint_steps_info()

    def _handle_checkpoint_restore(self, params: dict[str, Any]) -> dict[str, Any]:
        return self._restore_checkpoint(name=params.get("name"), index=params.get("index"))

    def _handle_scene_summary(self, _params: dict[str, Any]) -> dict[str, Any]:
        return self._scene_summary()

    def _handle_scene_inspect(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import api as blinder_api

        evaluated = bool(params.get("evaluated", True))
        target = params.get("name")
        if target is not None:
            if not isinstance(target, str):
                raise RpcError(ERR_INVALID_PARAMS, "'name' must be a string when provided")
            try:
                return {"object": blinder_api.inspect_object(target, evaluated=evaluated)}
            except KeyError as exc:
                raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

        blinder_api.sync()
        depsgraph = blinder.context.evaluated_depsgraph_get() if evaluated else None
        return {
            "scene_name": blinder.context.scene.name if blinder.context.scene else None,
            "objects": [
                blinder_api.inspect_object(obj, evaluated=evaluated, _depsgraph=depsgraph)
                for obj in blinder_api.list_objects()
            ],
        }

    def _handle_scene_reset(self, _params: dict[str, Any]) -> dict[str, Any]:
        return self._reset_scene()

    def _handle_scene_import_asset(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import api as blinder_api

        filepath = params.get("filepath")
        if not isinstance(filepath, str) or not filepath.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'filepath' must be a non-empty file path")
        allowed = {
            "format",
            "collection",
            "options",
            "generator",
            "max_triangles",
            "preserve_normals",
            "retain_metrics",
        }
        unknown = set(params.keys()) - allowed - {"filepath", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown scene.import_asset params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        if "options" in kwargs and kwargs["options"] is not None and not isinstance(kwargs["options"], dict):
            raise RpcError(ERR_INVALID_PARAMS, "'options' must be an object")
        if "generator" in kwargs and kwargs["generator"] is not None and not isinstance(kwargs["generator"], str):
            raise RpcError(ERR_INVALID_PARAMS, "'generator' must be a string")
        for flag in ("preserve_normals", "retain_metrics"):
            if flag in kwargs and not isinstance(kwargs[flag], bool):
                raise RpcError(ERR_INVALID_PARAMS, f"{flag!r} must be a boolean")
        if "max_triangles" in kwargs and kwargs["max_triangles"] is not None:
            cap = kwargs["max_triangles"]
            if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
                raise RpcError(ERR_INVALID_PARAMS, "'max_triangles' must be a positive integer")
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                imported = blinder_api.import_asset(filepath, **kwargs)
            stage_metrics = blinder_api.take_import_stage_metrics()
            self._check_budgets("post_import")
            imported_meshes = [o for o in imported if o.type == "MESH"]
            agg_bounds: dict[str, Any] | None = None
            if imported_meshes:
                per = [blinder_api.bounds(o) for o in imported_meshes]
                bmin = [min(p["min"][i] for p in per) for i in range(3)]
                bmax = [max(p["max"][i] for p in per) for i in range(3)]
                agg_bounds = {
                    "min": [round(v, 6) for v in bmin],
                    "max": [round(v, 6) for v in bmax],
                    "center": [round((bmin[i] + bmax[i]) * 0.5, 6) for i in range(3)],
                    "dimensions": [round(bmax[i] - bmin[i], 6) for i in range(3)],
                }
            previews = []
            generator_ids = []
            for obj in imported:
                generator_id = obj.get("blinder_generator")
                if generator_id:
                    generator_ids.append(str(generator_id))
                preview = obj.get("blinder_generator_preview") or ""
                if preview:
                    previews.append(str(preview))
            report = {
                "filepath": os.path.abspath(filepath),
                "imported_count": len(imported),
                "imported_objects": [{"name": o.name, "type": o.type} for o in imported],
                "bounds_world": agg_bounds,
                "generator": generator_ids[0] if generator_ids else None,
                "preview_mp4": previews[0] if previews else None,
                "reports": self._drain_reports(),
            }
            if params.get("max_triangles") is not None:
                rows = []
                for obj in imported:
                    if obj.type != "MESH":
                        continue
                    raw = obj.get("blinder_raw_triangles")
                    final = obj.get("blinder_final_triangles")
                    if raw is None or final is None:
                        continue
                    rows.append({
                        "name": obj.name,
                        "raw_triangles": int(raw),
                        "final_triangles": int(final),
                        "decimated": bool(obj.get("blinder_decimated")),
                    })
                report["triangles"] = {
                    "max_triangles": int(params["max_triangles"]),
                    "raw_triangles": sum(row["raw_triangles"] for row in rows),
                    "final_triangles": sum(row["final_triangles"] for row in rows),
                    "decimated": any(row["decimated"] for row in rows),
                    "objects": rows,
                }
            if stage_metrics is not None:
                report["stage_metrics"] = stage_metrics
            return report
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except RpcError:
            raise
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"scene.import_asset failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_scene_ir_compile(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import scene_ir as blinder_ir

        spec = params.get("spec")
        if not isinstance(spec, dict):
            raise RpcError(ERR_INVALID_PARAMS, "'spec' must be a Scene IR object")
        unknown = set(params.keys()) - {"spec", "clear", "base_dir", "run_exports", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown scene_ir.compile params: {sorted(unknown)}")
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                clear = bool(params.get("clear", True))
                result = blinder_ir.compile_scene_ir(
                    spec,
                    clear=clear,
                    base_dir=params.get("base_dir"),
                    run_exports=bool(params.get("run_exports", False)),
                )
            if clear:
                self._rebaseline_checkpoint_side_state(clear_references=True)
            self._check_budgets("post_scene_ir_compile")
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except RpcError:
            raise
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"scene_ir.compile failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_scene_ir_extract(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import scene_ir as blinder_ir

        unknown = set(params.keys()) - {"include_node_graphs", "freeze_uvs"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown scene_ir.extract params: {sorted(unknown)}")
        return blinder_ir.extract_scene_ir(
            include_node_graphs=bool(params.get("include_node_graphs", True)),
            freeze_uvs=bool(params.get("freeze_uvs", False)),
        )

    def _handle_scene_ir_save(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import scene_ir as blinder_ir

        filepath = params.get("filepath")
        if not isinstance(filepath, str) or not filepath.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'filepath' must be a non-empty file path")
        unknown = set(params.keys()) - {"filepath", "spec", "include_node_graphs", "create_dirs", "freeze_uvs"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown scene_ir.save params: {sorted(unknown)}")
        try:
            return blinder_ir.save_scene_ir(
                filepath,
                spec=params.get("spec"),
                include_node_graphs=bool(params.get("include_node_graphs", True)),
                freeze_uvs=bool(params.get("freeze_uvs", False)),
                create_dirs=bool(params.get("create_dirs", True)),
            )
        except (ValueError, TypeError, OSError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"scene_ir.save failed: {exc}") from exc

    def _handle_scene_ir_load(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import scene_ir as blinder_ir

        filepath = params.get("filepath")
        if not isinstance(filepath, str) or not filepath.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'filepath' must be a non-empty file path")
        unknown = set(params.keys()) - {"filepath", "clear", "run_exports", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown scene_ir.load params: {sorted(unknown)}")
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                clear = bool(params.get("clear", True))
                result = blinder_ir.load_scene_ir(
                    filepath,
                    clear=clear,
                    run_exports=bool(params.get("run_exports", False)),
                )
            if clear:
                self._rebaseline_checkpoint_side_state(clear_references=True)
            self._check_budgets("post_scene_ir_load")
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except RpcError:
            raise
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"scene_ir.load failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_scene_ir_patch(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import scene_ir as blinder_ir

        patch = params.get("patch")
        if not isinstance(patch, dict):
            raise RpcError(ERR_INVALID_PARAMS, "'patch' must be a dict")
        unknown = set(params.keys()) - {"filepath", "spec", "patch", "save", "recompile", "clear", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown scene_ir.patch params: {sorted(unknown)}")
        if "filepath" in params and "spec" in params:
            raise RpcError(ERR_INVALID_PARAMS, "Provide at most one of 'filepath' or 'spec'")
        target = params.get("filepath") if "filepath" in params else params.get("spec")
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                recompile = bool(params.get("recompile", True))
                clear = bool(params.get("clear", True))
                result = blinder_ir.patch_scene_ir(
                    target,
                    patch,
                    save=bool(params.get("save", True)),
                    recompile=recompile,
                    clear=clear,
                )
            if recompile and clear:
                self._rebaseline_checkpoint_side_state(clear_references=True)
            self._check_budgets("post_scene_ir_patch")
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except RpcError:
            raise
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"scene_ir.patch failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_usd_inspect(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import usd_tools

        filepath = params.get("filepath")
        if not isinstance(filepath, str) or not filepath.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'filepath' must be a non-empty file path")
        unknown = set(params.keys()) - {"filepath", "max_prims"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown usd.inspect params: {sorted(unknown)}")
        try:
            return usd_tools.inspect_usd_stage(filepath, max_prims=int(params.get("max_prims", 500)))
        except (FileNotFoundError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"usd.inspect failed: {exc}") from exc

    def _handle_usd_compose(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import usd_tools

        output_usda = params.get("output_usda") or params.get("filepath")
        sublayers = params.get("sublayers")
        if not isinstance(output_usda, str) or not output_usda.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'output_usda' must be a non-empty .usda file path")
        if not isinstance(sublayers, list) or not sublayers:
            raise RpcError(ERR_INVALID_PARAMS, "'sublayers' must be a non-empty list of USD layer paths")
        unknown = set(params.keys()) - {
            "output_usda",
            "filepath",
            "sublayers",
            "up_axis",
            "meters_per_unit",
            "default_prim",
            "relative_paths",
            "create_dirs",
        }
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown usd.compose params: {sorted(unknown)}")
        try:
            return usd_tools.compose_usd_layers(
                output_usda,
                sublayers,
                up_axis=str(params.get("up_axis", "Y")),
                meters_per_unit=float(params.get("meters_per_unit", 1.0)),
                default_prim=params.get("default_prim"),
                relative_paths=bool(params.get("relative_paths", True)),
                create_dirs=bool(params.get("create_dirs", True)),
            )
        except (ValueError, TypeError, OSError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"usd.compose failed: {exc}") from exc

    def _handle_usd_variant_set(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import usd_tools

        output_usda = params.get("output_usda") or params.get("filepath")
        prim_path = params.get("prim_path")
        variant_set_name = params.get("variant_set_name")
        variants = params.get("variants")
        if not isinstance(output_usda, str) or not output_usda.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'output_usda' must be a non-empty .usda file path")
        if not isinstance(prim_path, str) or not prim_path.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'prim_path' must be an absolute prim path")
        if not isinstance(variant_set_name, str) or not variant_set_name.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'variant_set_name' must be a non-empty string")
        if not isinstance(variants, dict) or not variants:
            raise RpcError(ERR_INVALID_PARAMS, "'variants' must be a non-empty object")
        unknown = set(params.keys()) - {
            "output_usda",
            "filepath",
            "prim_path",
            "variant_set_name",
            "variants",
            "default_variant",
            "base_layer",
            "up_axis",
            "meters_per_unit",
            "relative_paths",
            "create_dirs",
        }
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown usd.variant_set params: {sorted(unknown)}")
        try:
            return usd_tools.create_usd_variant_set(
                output_usda,
                prim_path,
                variant_set_name,
                variants,
                default_variant=params.get("default_variant"),
                base_layer=params.get("base_layer"),
                up_axis=str(params.get("up_axis", "Y")),
                meters_per_unit=float(params.get("meters_per_unit", 1.0)),
                relative_paths=bool(params.get("relative_paths", True)),
                create_dirs=bool(params.get("create_dirs", True)),
            )
        except (ValueError, TypeError, OSError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"usd.variant_set failed: {exc}") from exc

    def _handle_usd_material_override(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import usd_tools

        output_usda = params.get("output_usda") or params.get("filepath")
        target_layer = params.get("target_layer")
        bindings = params.get("bindings")
        if not isinstance(output_usda, str) or not output_usda.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'output_usda' must be a non-empty .usda file path")
        if not isinstance(target_layer, str) or not target_layer.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'target_layer' must be a non-empty USD layer path")
        if not isinstance(bindings, list) or not bindings:
            raise RpcError(ERR_INVALID_PARAMS, "'bindings' must be a non-empty list")
        unknown = set(params.keys()) - {
            "output_usda",
            "filepath",
            "target_layer",
            "bindings",
            "up_axis",
            "meters_per_unit",
            "relative_paths",
            "create_dirs",
        }
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown usd.material_override params: {sorted(unknown)}")
        try:
            return usd_tools.create_usd_material_override_layer(
                output_usda,
                target_layer,
                bindings,
                up_axis=str(params.get("up_axis", "Y")),
                meters_per_unit=float(params.get("meters_per_unit", 1.0)),
                relative_paths=bool(params.get("relative_paths", True)),
                create_dirs=bool(params.get("create_dirs", True)),
            )
        except (ValueError, TypeError, OSError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"usd.material_override failed: {exc}") from exc

    def _coerce_resolution(self, value: Any) -> None:
        if (
            not isinstance(value, (list, tuple))
            or len(value) != 2
            or any(not isinstance(v, int) or isinstance(v, bool) or v < 4 or v > 4096 for v in value)
        ):
            raise RpcError(ERR_INVALID_PARAMS, "'resolution' must be [width, height] in [4..4096]")

    def _coerce_samples(self, value: Any) -> None:
        if not isinstance(value, int) or isinstance(value, bool) or value < 1 or value > 4096:
            raise RpcError(ERR_INVALID_PARAMS, "'samples' must be an integer in [1..4096]")

    def _handle_anim_set_keyframes(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import animation

        target = params.get("target")
        keyframes = params.get("keyframes")
        if not isinstance(target, str) or not target.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be a non-empty object name")
        if not isinstance(keyframes, list) or not keyframes:
            raise RpcError(ERR_INVALID_PARAMS, "'keyframes' must be a non-empty list")
        unknown = set(params.keys()) - {"target", "keyframes", "interpolation", "frame_start", "frame_end", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown anim.set_keyframes params: {sorted(unknown)}")
        kwargs: dict[str, Any] = {}
        if "interpolation" in params:
            kwargs["interpolation"] = params["interpolation"]
        if "frame_start" in params:
            kwargs["frame_start"] = params["frame_start"]
        if "frame_end" in params:
            kwargs["frame_end"] = params["frame_end"]
        try:
            return animation.set_keyframes(target, keyframes, **kwargs)
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"anim.set_keyframes failed: {exc}") from exc

    def _handle_anim_set_frame(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import animation

        if "frame" not in params:
            raise RpcError(ERR_INVALID_PARAMS, "'frame' is required")
        unknown = set(params.keys()) - {"frame", "targets", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown anim.set_frame params: {sorted(unknown)}")
        kwargs: dict[str, Any] = {}
        if "targets" in params:
            kwargs["targets"] = params["targets"]
        try:
            return animation.set_frame(params["frame"], **kwargs)
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"anim.set_frame failed: {exc}") from exc

    def _handle_anim_turntable(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import animation

        unknown = set(params.keys()) - {
            "targets",
            "frames",
            "start_frame",
            "axis",
            "revolutions",
            "mode",
            "rig_name",
            "timeout_s",
        }
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown anim.turntable params: {sorted(unknown)}")
        kwargs: dict[str, Any] = {}
        for key in ("frames", "start_frame", "axis", "revolutions", "mode", "rig_name"):
            if key in params:
                kwargs[key] = params[key]
        try:
            return animation.create_turntable(params.get("targets"), **kwargs)
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"anim.turntable failed: {exc}") from exc

    def _handle_anim_render_turntable(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import animation

        output_dir = params.get("output_dir")
        if not isinstance(output_dir, str) or not output_dir:
            raise RpcError(ERR_INVALID_PARAMS, "'output_dir' must be a non-empty string")
        allowed = {
            "targets",
            "frames",
            "elevation_deg",
            "resolution",
            "samples",
            "mode",
            "engine",
            "contact_sheet",
            "sheet_columns",
            "start_angle_deg",
            "use_scene_animation",
            "frame_start",
            "frame_end",
            "lighting_preset",
            "attribute",
            "attribute_range",
            "attribute_palette",
        }
        unknown = set(params.keys()) - allowed - {"output_dir", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown anim.render_turntable params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        if "resolution" in kwargs:
            self._coerce_resolution(kwargs["resolution"])
        if "samples" in kwargs:
            self._coerce_samples(kwargs["samples"])
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = animation.render_turntable(output_dir, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(
                ERR_EXECUTION, f"anim.render_turntable failed: {exc}", {"reports": self._drain_reports()}
            ) from exc

    def _handle_anim_clear(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import animation

        unknown = set(params.keys()) - {"targets", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown anim.clear params: {sorted(unknown)}")
        try:
            return animation.clear_animation(params.get("targets"))
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"anim.clear failed: {exc}") from exc

    def _handle_render_probe(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import render as blinder_render

        prefer_gpu = bool(params.get("prefer_gpu", True))
        apply_choice = bool(params.get("apply", False))
        return blinder_render.probe_render_devices(prefer_gpu=prefer_gpu, apply=apply_choice)

    def _handle_render_view(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import render as blinder_render

        filepath = params.get("filepath")
        if not isinstance(filepath, str) or not filepath:
            raise RpcError(ERR_INVALID_PARAMS, "'filepath' must be a non-empty string")
        allowed = {
            "compare_to",
            "targets",
            "view",
            "azimuth_deg",
            "elevation_deg",
            "resolution",
            "samples",
            "lens",
            "margin",
            "transparent",
            "auto_light",
            "background_color",
            "device",
            "use_denoising",
            "mode",
            "lighting_preset",
            "look_at",
            "distance",
            "camera",
            "attribute",
            "attribute_range",
            "attribute_palette",
            "dof",
            "motion_blur",
            "shutter",
            "sensor_width",
            "shift_x",
            "shift_y",
            "format",
            "color_management",
            "bloom",
            "post",
            "aovs",
            "passes",
            "multilayer_exr",
            "aov_format",
            "projection",
            "ortho_scale",
        }
        unknown = set(params.keys()) - allowed - {"filepath", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown render.view params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        if "resolution" in kwargs:
            res = kwargs["resolution"]
            if (
                not isinstance(res, (list, tuple))
                or len(res) != 2
                or any(not isinstance(v, int) or v < 4 or v > 4096 for v in res)
            ):
                raise RpcError(ERR_INVALID_PARAMS, "'resolution' must be [width, height] in [4..4096]")
        if "samples" in kwargs:
            s = kwargs["samples"]
            if not isinstance(s, int) or isinstance(s, bool) or s < 1 or s > 4096:
                raise RpcError(ERR_INVALID_PARAMS, "'samples' must be an integer in [1..4096]")

        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_render.render_view(filepath, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"render.view failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_render_video(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import render as blinder_render

        filepath = params.get("filepath")
        if not isinstance(filepath, str) or not filepath.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'filepath' must be a non-empty string")
        allowed = {
            "targets",
            "move",
            "frames",
            "fps",
            "format",
            "colorspace",
            "view",
            "azimuth_deg",
            "elevation_deg",
            "azimuth_end_deg",
            "elevation_end_deg",
            "resolution",
            "samples",
            "lens",
            "margin",
            "auto_light",
            "device",
            "use_denoising",
            "mode",
            "transparent",
            "background_color",
            "attribute",
            "attribute_range",
            "attribute_palette",
            "audio",
            "use_scene_animation",
            "frame_start",
            "frame_end",
            "frame_step",
            "camera",
            "camera_path",
            "dof",
            "motion_blur",
            "shutter",
            "sensor_width",
            "shift_x",
            "shift_y",
            "color_management",
            "bloom",
        }
        unknown = set(params.keys()) - allowed - {"filepath", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown render.video params: {sorted(unknown)}")
        kwargs = {key: params[key] for key in params if key in allowed}
        if "resolution" in kwargs:
            self._coerce_resolution(kwargs["resolution"])
        if "samples" in kwargs:
            self._coerce_samples(kwargs["samples"])
        if "frames" in kwargs:
            frame_count = kwargs["frames"]
            if isinstance(frame_count, bool) or not isinstance(frame_count, int) or frame_count < 1 or frame_count > 2400:
                raise RpcError(ERR_INVALID_PARAMS, "'frames' must be an integer in [1..2400]")
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_render.render_video(filepath, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"render.video failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_reference_register(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import render as blinder_render

        object_name = params.get("object")
        if not isinstance(object_name, str) or not object_name.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'object' must be a non-empty string")
        view = params.get("view")
        if not isinstance(view, str) or not view.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'view' must be a non-empty string")
        filepath = params.get("filepath")
        if not isinstance(filepath, str) or not filepath.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'filepath' must be a non-empty path")
        unknown = set(params.keys()) - {"object", "view", "filepath", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown reference.register params: {sorted(unknown)}")
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_render.register_reference(object_name, view=view, filepath=filepath)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"reference.register failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_render_multiview(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import render as blinder_render

        output_dir = params.get("output_dir")
        if not isinstance(output_dir, str) or not output_dir:
            raise RpcError(ERR_INVALID_PARAMS, "'output_dir' must be a non-empty string")
        allowed = {
            "targets",
            "views",
            "resolution",
            "samples",
            "lens",
            "margin",
            "transparent",
            "auto_light",
            "background_color",
            "device",
            "use_denoising",
            "contact_sheet",
            "contact_sheet_cols",
            "prefix",
            "mode",
            "lighting_preset",
            "look_at",
            "distance",
            "camera",
            "check_frame_obstruction",
            "max_obstructed_fraction",
            "obstruction_grid",
            "attribute",
            "attribute_range",
            "attribute_palette",
            "projection",
            "ortho_scale",
        }
        unknown = set(params.keys()) - allowed - {"output_dir", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown render.multiview params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        if "resolution" in kwargs:
            res = kwargs["resolution"]
            if (
                not isinstance(res, (list, tuple))
                or len(res) != 2
                or any(not isinstance(v, int) or v < 4 or v > 4096 for v in res)
            ):
                raise RpcError(ERR_INVALID_PARAMS, "'resolution' must be [width, height] in [4..4096]")
        if "samples" in kwargs:
            s = kwargs["samples"]
            if not isinstance(s, int) or isinstance(s, bool) or s < 1 or s > 4096:
                raise RpcError(ERR_INVALID_PARAMS, "'samples' must be an integer in [1..4096]")

        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_render.render_multiview(output_dir, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(
                ERR_EXECUTION, f"render.multiview failed: {exc}", {"reports": self._drain_reports()}
            ) from exc

    def _handle_bake_pbr(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import bake as blinder_bake

        target = params.get("target")
        output_dir = params.get("output_dir")
        if not isinstance(target, str) or not target:
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be a non-empty object name")
        if not isinstance(output_dir, str) or not output_dir:
            raise RpcError(ERR_INVALID_PARAMS, "'output_dir' must be a non-empty string")
        allowed = {
            "maps",
            "width",
            "height",
            "samples",
            "margin",
            "uv_layer",
            "source_objects",
            "cage_extrusion",
            "max_ray_distance",
            "cage_object",
            "normal_convention",
            "pack_orm",
            "pack",
            "device",
            "prefix",
            "material_slots",
            "per_material",
            "auto_cage",
            "per_material_extrusion",
            "clamp_self_intersections",
            "source_map",
            "check_coverage",
        }
        unknown = set(params.keys()) - allowed - {"target", "output_dir", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown bake.pbr params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        for dim_key in ("width", "height"):
            if dim_key in kwargs:
                v = kwargs[dim_key]
                if not isinstance(v, int) or isinstance(v, bool) or v < 4 or v > 8192:
                    raise RpcError(ERR_INVALID_PARAMS, f"{dim_key!r} must be an integer in [4..8192]")
        if "samples" in kwargs:
            s = kwargs["samples"]
            if not isinstance(s, int) or isinstance(s, bool) or s < 1 or s > 4096:
                raise RpcError(ERR_INVALID_PARAMS, "'samples' must be an integer in [1..4096]")

        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_bake.bake_pbr(target, output_dir, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"bake.pbr failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _texture_common_kwargs(self, params: dict[str, Any], allowed: set[str]) -> dict[str, Any]:
        unknown = set(params.keys()) - allowed - {"timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown textures params: {sorted(unknown)}")
        kwargs = {key: params[key] for key in params if key in allowed}
        if "resolution" in kwargs:
            value = kwargs["resolution"]
            if isinstance(value, bool) or not isinstance(value, int) or value < 4 or value > 8192:
                raise RpcError(ERR_INVALID_PARAMS, "'resolution' must be an integer in [4..8192]")
        if "samples" in kwargs:
            value = kwargs["samples"]
            if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 4096:
                raise RpcError(ERR_INVALID_PARAMS, "'samples' must be an integer in [1..4096]")
        if "margin" in kwargs:
            value = kwargs["margin"]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > 64:
                raise RpcError(ERR_INVALID_PARAMS, "'margin' must be an integer in [0..64]")
        if "maps" in kwargs:
            maps = kwargs["maps"]
            if not isinstance(maps, list) or not maps or any(not isinstance(item, str) or not item for item in maps):
                raise RpcError(ERR_INVALID_PARAMS, "'maps' must be a non-empty list of map names")
        for flag in ("pack_orm", "assign", "auto_uv", "pack_into_blend", "per_material"):
            if flag in kwargs and not isinstance(kwargs[flag], bool):
                raise RpcError(ERR_INVALID_PARAMS, f"{flag!r} must be a boolean")
        return kwargs

    def _handle_textures_bake_material(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import textures as blinder_textures

        target = params.get("target")
        output_dir = params.get("output_dir")
        if not isinstance(target, str) or not target:
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be a non-empty object name")
        if not isinstance(output_dir, str) or not output_dir:
            raise RpcError(ERR_INVALID_PARAMS, "'output_dir' must be a non-empty string")
        kwargs = self._texture_common_kwargs(
            {key: value for key, value in params.items() if key not in ("target", "output_dir")},
            {
                "resolution",
                "samples",
                "maps",
                "pack_orm",
                "material_name",
                "assign",
                "auto_uv",
                "pack_into_blend",
                "margin",
                "per_material",
            },
        )
        if "material_name" in kwargs and not isinstance(kwargs["material_name"], str):
            raise RpcError(ERR_INVALID_PARAMS, "'material_name' must be a string")
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_textures.bake_material_to_pbr(target, output_dir, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError, FileNotFoundError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(
                ERR_EXECUTION, f"textures.bake_material failed: {exc}", {"reports": self._drain_reports()}
            ) from exc

    def _handle_textures_bake_scene(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import textures as blinder_textures

        output_dir = params.get("output_dir")
        if not isinstance(output_dir, str) or not output_dir:
            raise RpcError(ERR_INVALID_PARAMS, "'output_dir' must be a non-empty string")
        kwargs = self._texture_common_kwargs(
            {key: value for key, value in params.items() if key != "output_dir"},
            {"targets", "resolution", "samples", "maps", "pack_orm", "assign", "auto_uv", "per_material"},
        )
        if "targets" in kwargs and (
            not isinstance(kwargs["targets"], list) or any(not isinstance(item, str) or not item for item in kwargs["targets"])
        ):
            raise RpcError(ERR_INVALID_PARAMS, "'targets' must be a list of object names")
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_textures.bake_scene_materials(output_dir, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError, FileNotFoundError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(
                ERR_EXECUTION, f"textures.bake_scene failed: {exc}", {"reports": self._drain_reports()}
            ) from exc

    def _handle_textures_inspect(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import textures as blinder_textures

        target = params.get("target")
        if not isinstance(target, str) or not target:
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be a non-empty object or material name")
        unknown = set(params.keys()) - {"target", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown textures.inspect params: {sorted(unknown)}")
        try:
            return blinder_textures.inspect_material_textures(target)
        except (KeyError, TypeError, ValueError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_inspect_mesh(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import inspect as blinder_inspect

        target = params.get("name")
        if not isinstance(target, str) or not target:
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty mesh object name")
        evaluated = bool(params.get("evaluated", True))
        try:
            return blinder_inspect.inspect_mesh_geometry(target, evaluated=evaluated)
        except (KeyError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_inspect_scene(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import inspect as blinder_inspect

        evaluated = bool(params.get("evaluated", True))
        return blinder_inspect.inspect_scene(evaluated=evaluated)

    def _handle_spatial_intersections(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import spatial as blinder_spatial

        allowed = {
            "targets",
            "evaluated",
            "ignore_parent_child",
            "touch_epsilon",
            "include_touching",
            "socket_pairs",
            "respect_socket_metadata",
            "include_socketed",
            "include_contact_report",
        }
        unknown = set(params.keys()) - allowed - {"timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown spatial.intersections params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        for bkey in (
            "evaluated",
            "ignore_parent_child",
            "include_touching",
            "respect_socket_metadata",
            "include_socketed",
            "include_contact_report",
        ):
            if bkey in kwargs and not isinstance(kwargs[bkey], bool):
                raise RpcError(ERR_INVALID_PARAMS, f"{bkey!r} must be a boolean")
        timeout_s = self._effective_timeout(params)
        try:
            with self._timeout_guard(timeout_s):
                return blinder_spatial.check_intersections(**kwargs)
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc)) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_spatial_grounding(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import spatial as blinder_spatial

        allowed = {"targets", "ground_z", "tolerance", "evaluated"}
        unknown = set(params.keys()) - allowed - {"timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown spatial.grounding params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        if "evaluated" in kwargs and not isinstance(kwargs["evaluated"], bool):
            raise RpcError(ERR_INVALID_PARAMS, "'evaluated' must be a boolean")
        timeout_s = self._effective_timeout(params)
        try:
            with self._timeout_guard(timeout_s):
                return blinder_spatial.check_grounding(**kwargs)
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc)) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_spatial_snap_to_ground(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import spatial as blinder_spatial

        targets = params.get("targets")
        if targets is None:
            raise RpcError(ERR_INVALID_PARAMS, "'targets' is required")
        allowed = {"targets", "ground_z", "evaluated"}
        unknown = set(params.keys()) - allowed
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown spatial.snap_to_ground params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed and k != "targets"}
        try:
            return {"snapped": blinder_spatial.snap_to_ground(targets, **kwargs)}
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_spatial_place_on_top(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import spatial as blinder_spatial

        target = params.get("target")
        support = params.get("support")
        if not isinstance(target, str) or not target:
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be a non-empty object name")
        if not isinstance(support, str) or not support:
            raise RpcError(ERR_INVALID_PARAMS, "'support' must be a non-empty object name")
        allowed = {"offset", "align_xy", "evaluated"}
        unknown = set(params.keys()) - allowed - {"target", "support"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown spatial.place_on_top params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        try:
            return blinder_spatial.place_on_top(target, support, **kwargs)
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_spatial_align(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import spatial as blinder_spatial

        targets = params.get("targets")
        if not isinstance(targets, list) or not targets:
            raise RpcError(ERR_INVALID_PARAMS, "'targets' must be a non-empty list of object names")
        allowed = {"axis", "mode", "reference", "evaluated"}
        unknown = set(params.keys()) - allowed - {"targets"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown spatial.align params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        try:
            return {"aligned": blinder_spatial.align_objects(targets, **kwargs)}
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_spatial_raycast(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import spatial as blinder_spatial

        origin = params.get("origin")
        direction = params.get("direction")
        if not isinstance(origin, (list, tuple)) or len(origin) != 3:
            raise RpcError(ERR_INVALID_PARAMS, "'origin' must be a [x, y, z] list")
        if not isinstance(direction, (list, tuple)) or len(direction) != 3:
            raise RpcError(ERR_INVALID_PARAMS, "'direction' must be a [x, y, z] list")
        allowed = {"max_distance", "targets", "evaluated"}
        unknown = set(params.keys()) - allowed - {"origin", "direction"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown spatial.raycast params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        try:
            return blinder_spatial.raycast(origin, direction, **kwargs)
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_nodes_presets(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import nodes as blinder_nodes

        if params:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown nodes.presets params: {sorted(params.keys())}")
        return blinder_nodes.list_material_presets()

    def _handle_nodes_build_shader(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import nodes as blinder_nodes

        name = params.get("name")
        spec = params.get("spec")
        if not isinstance(name, str) or not name.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty string")
        if not isinstance(spec, dict):
            raise RpcError(ERR_INVALID_PARAMS, "'spec' must be a declarative node-graph object")
        allowed = {"assign_to", "replace"}
        unknown = set(params.keys()) - allowed - {"name", "spec"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown nodes.build_shader params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        if "replace" in kwargs and not isinstance(kwargs["replace"], bool):
            raise RpcError(ERR_INVALID_PARAMS, "'replace' must be a boolean")
        try:
            return blinder_nodes.build_shader_graph(name, spec, **kwargs)
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_nodes_create_material_preset(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import nodes as blinder_nodes

        preset = params.get("preset")
        if not isinstance(preset, str) or not preset.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'preset' must be a non-empty preset name")
        allowed = {"name", "params", "assign_to", "replace"}
        unknown = set(params.keys()) - allowed - {"preset"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown nodes.create_material_preset params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        if "replace" in kwargs and not isinstance(kwargs["replace"], bool):
            raise RpcError(ERR_INVALID_PARAMS, "'replace' must be a boolean")
        try:
            return blinder_nodes.create_material_preset(preset, **kwargs)
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_nodes_build_geometry(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import nodes as blinder_nodes

        name = params.get("name")
        spec = params.get("spec")
        if not isinstance(name, str) or not name.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty string")
        if not isinstance(spec, dict):
            raise RpcError(ERR_INVALID_PARAMS, "'spec' must be a declarative node-graph object")
        allowed = {"target", "modifier_name", "modifier_inputs", "apply_modifier", "replace"}
        unknown = set(params.keys()) - allowed - {"name", "spec"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown nodes.build_geometry params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        for bk in ("apply_modifier", "replace"):
            if bk in kwargs and not isinstance(kwargs[bk], bool):
                raise RpcError(ERR_INVALID_PARAMS, f"{bk!r} must be a boolean")
        try:
            return blinder_nodes.build_geometry_nodes(name, spec, **kwargs)
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_nodes_set_inputs(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import nodes as blinder_nodes

        target = params.get("target")
        modifier_name = params.get("modifier_name")
        inputs = params.get("inputs")
        if not isinstance(target, str) or not target:
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be a non-empty object name")
        if not isinstance(modifier_name, str) or not modifier_name:
            raise RpcError(ERR_INVALID_PARAMS, "'modifier_name' must be a non-empty modifier name")
        if not isinstance(inputs, dict):
            raise RpcError(ERR_INVALID_PARAMS, "'inputs' must be an object mapping socket names to values")
        unknown = set(params.keys()) - {"target", "modifier_name", "inputs"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown nodes.set_inputs params: {sorted(unknown)}")
        try:
            return blinder_nodes.set_geometry_node_inputs(target, modifier_name, inputs)
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_nodes_inspect(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import nodes as blinder_nodes

        target = params.get("target")
        if not isinstance(target, str) or not target:
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be a material, node group, or object name")
        allowed = {"tree_type", "modifier_name"}
        unknown = set(params.keys()) - allowed - {"target"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown nodes.inspect params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        try:
            return blinder_nodes.inspect_node_tree(target, **kwargs)
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_nodes_patch(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import nodes as blinder_nodes

        target = params.get("target")
        patch = params.get("patch")
        if not isinstance(target, str) or not target:
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be a material, node group, or object name")
        if not isinstance(patch, dict):
            raise RpcError(ERR_INVALID_PARAMS, "'patch' must be a patch object")
        allowed = {"tree_type", "modifier_name"}
        unknown = set(params.keys()) - allowed - {"target", "patch"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown nodes.patch params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        try:
            return blinder_nodes.patch_node_tree(target, patch, **kwargs)
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_qa_validate(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import qa as blinder_qa

        allowed = {
            "targets",
            "preset",
            "evaluated",
            "max_triangles",
            "max_vertices",
            "min_dimension",
            "max_dimension",
            "max_material_slots_per_mesh",
            "rules",
            "fail_on_warnings",
            "include_mesh_reports",
            "allow_exact_uv_stacks",
            "cross_material_uv_overlaps",
            "max_uv_stretch",
            "max_texel_density_spread",
            "per_material_texel_density",
            "stacked_materials",
            "tiled_uv_layers",
            "check_frame_obstruction",
            "max_obstructed_fraction",
            "obstruction_grid",
        }
        unknown = set(params.keys()) - allowed - {"timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown qa.validate params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        for bool_key in (
            "evaluated",
            "fail_on_warnings",
            "include_mesh_reports",
            "allow_exact_uv_stacks",
            "cross_material_uv_overlaps",
            "per_material_texel_density",
            "check_frame_obstruction",
        ):
            if bool_key in kwargs and not isinstance(kwargs[bool_key], bool):
                raise RpcError(ERR_INVALID_PARAMS, f"{bool_key!r} must be a boolean")
        timeout_s = self._effective_timeout(params)
        try:
            with self._timeout_guard(timeout_s):
                return blinder_qa.validate_asset(**kwargs)
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc)) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"qa.validate failed: {exc}") from exc

    def _handle_export_profiles(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import export as blinder_export
        from . import qa as blinder_qa

        unknown = set(params.keys()) - {"name"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown export.profiles params: {sorted(unknown)}")
        name = params.get("name")
        if name is not None:
            if not isinstance(name, str) or not name:
                raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty profile name")
            try:
                return {"profile": blinder_export.get_export_profile(name)}
            except KeyError as exc:
                raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
        return {
            "profiles": blinder_export.list_export_profiles(),
            "qa_presets": {
                k: {
                    "description": v["description"],
                    "limits": dict(v["limits"]),
                }
                for k, v in blinder_qa.QA_PRESETS.items()
            },
        }

    def _handle_export_asset(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import export as blinder_export
        from . import qa as blinder_qa

        filepath = params.get("filepath")
        if not isinstance(filepath, str) or not filepath:
            raise RpcError(ERR_INVALID_PARAMS, "'filepath' must be a non-empty string")
        allowed = {
            "profile",
            "targets",
            "qa_enabled",
            "qa_preset",
            "qa_strict",
            "qa_options",
            "options",
            "create_dirs",
            "write_manifest",
            "auto_uv",
            "post_export_audit",
            "audit_strict",
            "triangulate_ngons",
        }
        unknown = set(params.keys()) - allowed - {"filepath", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown export.asset params: {sorted(unknown)}")
        kwargs = {k: params[k] for k in params if k in allowed}
        for bool_key in ("qa_enabled", "qa_strict", "create_dirs", "write_manifest", "auto_uv",
                         "post_export_audit", "audit_strict", "triangulate_ngons"):
            if bool_key in kwargs and not isinstance(kwargs[bool_key], bool):
                raise RpcError(ERR_INVALID_PARAMS, f"{bool_key!r} must be a boolean")

        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            def _export():
                with self._timeout_guard(timeout_s):
                    return blinder_export.export_asset(filepath, **kwargs)

            result, stderr_text = _call_capturing_stderr(_export)
            reports = self._drain_reports() + _io_log_reports(stderr_text)
            result["reports"] = reports
            result["warnings"] += [
                item["message"]
                for item in reports
                if str(item.get("type", "")).upper() in {"WARNING", "ERROR", "FATAL", "CRITICAL"}
            ]
            return result
        except blinder_qa.AssetValidationError as exc:
            raise RpcError(
                ERR_VALIDATION,
                str(exc),
                {"qa": exc.report, "reports": self._drain_reports()},
            ) from exc
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"export.asset failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_introspect_api(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import introspect as blinder_introspect

        unknown = set(params.keys()) - {"module", "search"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown introspect.api params: {sorted(unknown)}")
        try:
            return blinder_introspect.get_api_reference(
                module=params.get("module"),
                search=params.get("search"),
            )
        except (ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_introspect_operator(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import introspect as blinder_introspect

        unknown = set(params.keys()) - {"operator"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown introspect.operator params: {sorted(unknown)}")
        op_id = params.get("operator")
        if not isinstance(op_id, str) or not op_id:
            raise RpcError(ERR_INVALID_PARAMS, "'operator' must be a non-empty '<category>.<name>' string")
        try:
            return blinder_introspect.describe_operator(op_id)
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_introspect_rna(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import introspect as blinder_introspect

        unknown = set(params.keys()) - {"type_name", "search", "include_sockets"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown introspect.rna params: {sorted(unknown)}")
        type_name = params.get("type_name")
        if not isinstance(type_name, str) or not type_name:
            raise RpcError(ERR_INVALID_PARAMS, "'type_name' must be a non-empty blinder.types name")
        include_sockets = params.get("include_sockets", True)
        if not isinstance(include_sockets, bool):
            raise RpcError(ERR_INVALID_PARAMS, "'include_sockets' must be a boolean")
        try:
            return blinder_introspect.describe_rna_type(
                type_name,
                search=params.get("search"),
                include_sockets=include_sockets,
            )
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_introspect_nodes(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import introspect as blinder_introspect

        unknown = set(params.keys()) - {"tree_type", "search", "limit"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown introspect.nodes params: {sorted(unknown)}")
        kwargs: dict[str, Any] = {}
        if "tree_type" in params:
            kwargs["tree_type"] = params["tree_type"]
        if "search" in params:
            kwargs["search"] = params["search"]
        if "limit" in params:
            kwargs["limit"] = params["limit"]
        try:
            return blinder_introspect.list_node_types(**kwargs)
        except (ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc

    def _handle_introspect_scene_ir(self, params: dict[str, Any]) -> dict[str, Any]:
        from .scene_ir_schema import load_scene_ir_schema

        if params:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown introspect.scene_ir params: {sorted(params.keys())}")
        schema = load_scene_ir_schema()
        return {
            "schema": schema,
            "schema_id": schema.get("$id"),
            "dialect": schema.get("$schema"),
        }

    def _handle_lighting_presets(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import lighting as blinder_lighting

        if params:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown lighting.presets params: {sorted(params.keys())}")
        return blinder_lighting.list_lighting_presets()

    def _handle_lighting_setup(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import lighting as blinder_lighting

        preset = params.get("preset", "studio_three_point")
        if not isinstance(preset, str) or not preset.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'preset' must be a non-empty lighting preset name")
        allowed = {
            "targets",
            "intensity",
            "rotation_deg",
            "color_temp_shift",
            "background_color",
            "backdrop",
            "backdrop_color",
            "backdrop_roughness",
            "hdri_path",
            "sun_elevation_deg",
            "sun_rotation_deg",
            "air_density",
            "dust_density",
            "strength",
            "collection_name",
            "replace",
        }
        unknown = set(params.keys()) - allowed - {"preset", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown lighting.setup params: {sorted(unknown)}")
        kwargs = {key: params[key] for key in params if key in allowed}
        for flag in ("backdrop", "replace"):
            if flag in kwargs and not isinstance(kwargs[flag], bool):
                raise RpcError(ERR_INVALID_PARAMS, f"{flag!r} must be a boolean")
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_lighting.setup_lighting(preset, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError, OSError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"lighting.setup failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_lighting_clear(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import lighting as blinder_lighting

        allowed = {"collection_name", "reset_world"}
        unknown = set(params.keys()) - allowed - {"timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown lighting.clear params: {sorted(unknown)}")
        kwargs = {key: params[key] for key in params if key in allowed}
        if "reset_world" in kwargs and not isinstance(kwargs["reset_world"], bool):
            raise RpcError(ERR_INVALID_PARAMS, "'reset_world' must be a boolean")
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_lighting.clear_lighting(**kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"lighting.clear failed: {exc}", {"reports": self._drain_reports()}) from exc
    def _handle_generators_catalog(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import generators as blinder_generators

        if params:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown generators.catalog params: {sorted(params)}")
        return blinder_generators.list_generators()

    def _handle_generators_generate(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import generators as blinder_generators

        allowed = {"kind", "name", "params", "location", "materials", "collection", "timeout_s"}
        unknown = set(params.keys()) - allowed
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown generators.generate params: {sorted(unknown)}")
        kind = params.get("kind")
        if not isinstance(kind, str) or not kind.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'kind' must be a generator name")
        gen_params = params.get("params", {})
        if gen_params is None:
            gen_params = {}
        if not isinstance(gen_params, dict):
            raise RpcError(ERR_INVALID_PARAMS, "'params' must be an object")
        call = dict(gen_params)
        if "name" in params and params["name"] is not None:
            if not isinstance(params["name"], str) or not params["name"].strip():
                raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty string")
            call["name"] = params["name"]
        if "location" in params and params["location"] is not None:
            call["location"] = params["location"]
        if "materials" in params and params["materials"] is not None:
            if not isinstance(params["materials"], dict):
                raise RpcError(ERR_INVALID_PARAMS, "'materials' must be an object")
            call["materials"] = params["materials"]
        if "collection" in params and params["collection"] is not None:
            call["collection"] = params["collection"]
        timeout_s = self._effective_timeout(params)
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_generators.generate_asset(kind, **call)
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc)) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"generators.generate failed: {exc}") from exc
        return {
            "kind": result["kind"],
            "name": result["root"].name,
            "root": result["root"].name,
            "parts": {role: part.name for role, part in result["parts"].items()},
            "bounds_world": result["bounds_world"],
            "params": result["params"],
        }

    def _handle_generators_scatter(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import generators as blinder_generators

        allowed = {
            "surface",
            "prototypes",
            "count",
            "seed",
            "min_spacing",
            "margin",
            "align_to_normal",
            "random_yaw",
            "scale_range",
            "max_attempts",
            "collection",
            "prefix",
            "timeout_s",
        }
        unknown = set(params.keys()) - allowed
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown generators.scatter params: {sorted(unknown)}")
        if not isinstance(params.get("surface"), str) or not params["surface"].strip():
            raise RpcError(ERR_INVALID_PARAMS, "'surface' must be an object name")
        prototypes = params.get("prototypes")
        if isinstance(prototypes, str):
            prototypes = [prototypes]
        if not isinstance(prototypes, list) or not prototypes:
            raise RpcError(ERR_INVALID_PARAMS, "'prototypes' must be a non-empty list of object names")
        kwargs = {key: params[key] for key in allowed - {"surface", "prototypes", "timeout_s"} if key in params}
        timeout_s = self._effective_timeout(params)
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_generators.scatter_on_surface(params["surface"], prototypes, **kwargs)
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc)) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"generators.scatter failed: {exc}") from exc
        return {
            "surface": result["surface"],
            "requested": result["requested"],
            "placed_count": result["placed_count"],
            "objects": [obj.name for obj in result["objects"]],
            "seed": result["seed"],
        }

    def _handle_optimize_repair(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import optimize as blinder_optimize

        allowed = {
            "target",
            "fill_holes",
            "hole_sides",
            "min_island_area",
            "min_island_faces",
            "fix_flipped",
            "dissolve_degenerate",
            "degenerate_distance",
            "timeout_s",
        }
        unknown = set(params.keys()) - allowed
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown optimize.repair params: {sorted(unknown)}")
        target = params.get("target")
        if not isinstance(target, str) or not target.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be an object name")
        for flag in ("fill_holes", "fix_flipped", "dissolve_degenerate"):
            if flag in params and not isinstance(params[flag], bool):
                raise RpcError(ERR_INVALID_PARAMS, f"{flag!r} must be a boolean")
        kwargs = {key: params[key] for key in allowed - {"target", "timeout_s"} if key in params}
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_optimize.repair_mesh(target, **kwargs)
            payload = blinder_optimize.rpc_view(result)
            payload["reports"] = self._drain_reports()
            return payload
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"optimize.repair failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_uv_apply(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import api as blinder_api

        action = params.get("action")
        target = params.get("target")
        if not isinstance(target, str) or not target.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be an object name")
        allowed_actions = {
            "smart_project",
            "unwrap",
            "cube_project",
            "cylinder_project",
            "sphere_project",
            "seams_from_islands",
            "minimize_stretch",
            "average_islands_scale",
            "pack",
            "texel_density",
            "lightmap",
            "export_layout",
            "repack_local",
            "repair_overlaps",
            "set_material_density",
        }
        if action not in allowed_actions:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown uv action: {action!r}")
        scoped_actions = {
            "unwrap",
            "seams_from_islands",
            "minimize_stretch",
            "average_islands_scale",
            "pack",
            "texel_density",
            "repack_local",
            "repair_overlaps",
            "set_material_density",
        }
        scope_keys = [key for key in ("material_slots", "face_indices", "island_ids") if key in params]
        if scope_keys and action not in scoped_actions:
            raise RpcError(ERR_INVALID_PARAMS, f"{action} does not accept {scope_keys}")
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                scope = {key: params[key] for key in scope_keys}

                def _flag(name: str, default: bool) -> bool:
                    if name not in params:
                        return default
                    if not isinstance(params[name], bool):
                        raise ValueError(f"{name} must be a boolean")
                    return params[name]

                if action == "smart_project":
                    blinder_api.uv_smart_project(
                        target,
                        angle_limit_deg=float(params.get("angle_limit_deg", 66.0)),
                        island_margin=float(params.get("island_margin", 0.02)),
                        uv_layer=params.get("uv_layer"),
                        adaptive_margin=_flag("adaptive_margin", True),
                        margin_budget=float(params.get("margin_budget", 0.25)),
                    )
                    result = {"object": target, "action": action}
                    margin_report = blinder_api.last_uv_margin_report()
                    if margin_report:
                        result["margin_report"] = margin_report
                elif action == "unwrap":
                    blinder_api.uv_unwrap(
                        target,
                        method=str(params.get("method", "ANGLE_BASED")),
                        margin=float(params.get("margin", 0.001)),
                        uv_layer=params.get("uv_layer"),
                        **scope,
                    )
                    result = {"object": target, "action": action}
                elif action == "cube_project":
                    blinder_api.uv_cube_project(target, cube_size=params.get("cube_size"), uv_layer=params.get("uv_layer"))
                    result = {"object": target, "action": action}
                elif action == "cylinder_project":
                    blinder_api.uv_cylinder_project(target, uv_layer=params.get("uv_layer"))
                    result = {"object": target, "action": action}
                elif action == "sphere_project":
                    blinder_api.uv_sphere_project(target, uv_layer=params.get("uv_layer"))
                    result = {"object": target, "action": action}
                elif action == "seams_from_islands":
                    report = blinder_api.uv_seams_from_islands(
                        target,
                        mark_seams=bool(params.get("mark_seams", True)),
                        mark_sharp=bool(params.get("mark_sharp", False)),
                        uv_layer=params.get("uv_layer"),
                        **scope,
                    )
                    result = {"object": target, "action": action, "changed": report["changed"], "seam_edges": report["seam_edges"]}
                elif action == "minimize_stretch":
                    blinder_api.uv_minimize_stretch(
                        target,
                        iterations=int(params.get("iterations", 16)),
                        blend=float(params.get("blend", 0.0)),
                        uv_layer=params.get("uv_layer"),
                        **scope,
                    )
                    result = {"object": target, "action": action}
                elif action == "average_islands_scale":
                    blinder_api.uv_average_islands_scale(target, uv_layer=params.get("uv_layer"), **scope)
                    result = {"object": target, "action": action}
                elif action == "pack":
                    blinder_api.uv_pack_islands(
                        target,
                        margin=float(params.get("margin", params.get("island_margin", 0.01))),
                        rotate=bool(params.get("rotate", True)),
                        scale=bool(params.get("scale", True)),
                        uv_layer=params.get("uv_layer"),
                        adaptive_margin=_flag("adaptive_margin", True),
                        margin_budget=float(params.get("margin_budget", 0.25)),
                        **scope,
                    )
                    result = {"object": target, "action": action}
                    margin_report = blinder_api.last_uv_margin_report()
                    if margin_report:
                        result["margin_report"] = margin_report
                elif action == "repack_local":
                    report = blinder_api.uv_repack_local(
                        target,
                        margin=float(params.get("margin", params.get("island_margin", 0.01))),
                        uv_layer=params.get("uv_layer"),
                        keep_stacks=_flag("keep_stacks", False),
                        stack_tolerance=float(params.get("stack_tolerance", 1e-4)),
                        adaptive_margin=_flag("adaptive_margin", True),
                        margin_budget=float(params.get("margin_budget", 0.25)),
                        **scope,
                    )
                    result = {"action": action, **report}
                elif action == "repair_overlaps":
                    report = blinder_api.uv_repair_overlaps(
                        target,
                        uv_layer=params.get("uv_layer"),
                        allow_exact_uv_stacks=_flag("allow_exact_uv_stacks", True),
                        cross_material=_flag("cross_material", False),
                        stacked_materials=params.get("stacked_materials"),
                        stack_tolerance=float(params.get("stack_tolerance", 1e-4)),
                        margin=float(params.get("margin", 0.01)),
                        split_seams=_flag("split_seams", True),
                        unwrap=_flag("unwrap", True),
                        adaptive_margin=_flag("adaptive_margin", True),
                        margin_budget=float(params.get("margin_budget", 0.25)),
                        max_unwrap_faces=int(params.get("max_unwrap_faces", 4096)),
                        **scope,
                    )
                    result = {"action": action, **report}
                elif action == "set_material_density":
                    densities = params.get("material_densities")
                    if not isinstance(densities, dict) or not densities:
                        raise ValueError("set_material_density requires material_densities")
                    report = blinder_api.uv_set_material_density(
                        target,
                        densities,
                        texture_size=float(params.get("texture_size", 1024.0)),
                        uv_layer=params.get("uv_layer"),
                        relative=_flag("relative", False),
                        base_density=None if params.get("base_density") is None else float(params["base_density"]),
                        repack=_flag("repack", False),
                        margin=float(params.get("margin", 0.01)),
                        **scope,
                    )
                    result = {"action": action, **report}
                elif action == "export_layout":
                    filepath = params.get("filepath")
                    if not isinstance(filepath, str) or not filepath.strip():
                        raise ValueError("export_layout requires filepath")
                    from .uv_layout import export_uv_layout

                    report = export_uv_layout(
                        target,
                        filepath,
                        mode=str(params.get("mode", "PNG")),
                        size=int(params.get("size", 256)),
                        opacity=float(params.get("opacity", 0.25)),
                        uv_layer=params.get("uv_layer"),
                    )
                    result = {"object": target, "action": action, **report}
                elif action == "lightmap":
                    names = params.get("names")
                    if names is None:
                        names = [target]
                    if not isinstance(names, list) or not names or not all(isinstance(item, str) and item.strip() for item in names):
                        raise ValueError("lightmap names must be a non-empty list of mesh names")
                    report = blinder_api.uv_lightmap(
                        names,
                        layer=str(params.get("uv_layer") or params.get("layer") or "Lightmap"),
                        margin=float(params.get("margin", params.get("island_margin", 0.02))),
                        density=None if "density" not in params else float(params["density"]),
                        texture_size=float(params.get("texture_size", 1024.0)),
                        angle_limit_deg=float(params.get("angle_limit_deg", 66.0)),
                    )
                    result = {"object": target, "action": action, **report}
                elif action == "texel_density":
                    if "density" not in params:
                        raise ValueError("texel_density requires density")
                    report = blinder_api.uv_set_texel_density(
                        target,
                        float(params["density"]),
                        texture_size=float(params.get("texture_size", 1024.0)),
                        uv_layer=params.get("uv_layer"),
                        **scope,
                    )
                    result = {
                        "object": target,
                        "action": action,
                        "islands_scaled": report["islands_scaled"],
                        "before": report["before"],
                        "after": report["after"],
                    }
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"uv.apply failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_optimize_cleanup(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import optimize as blinder_optimize

        allowed = {
            "target",
            "merge_distance",
            "remove_loose",
            "dissolve_degenerate",
            "recalc_normals",
            "triangulate",
            "guard_topology",
            "timeout_s",
        }
        unknown = set(params.keys()) - allowed
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown optimize.cleanup params: {sorted(unknown)}")
        target = params.get("target")
        if not isinstance(target, str) or not target.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be an object name")
        for flag in ("remove_loose", "dissolve_degenerate", "recalc_normals", "triangulate", "guard_topology"):
            if flag in params and not isinstance(params[flag], bool):
                raise RpcError(ERR_INVALID_PARAMS, f"{flag!r} must be a boolean")
        kwargs = {key: params[key] for key in allowed - {"target", "timeout_s"} if key in params}
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_optimize.cleanup_mesh(target, **kwargs)
            payload = blinder_optimize.rpc_view(result)
            payload["reports"] = self._drain_reports()
            return payload
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"optimize.cleanup failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_optimize_decimate(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import optimize as blinder_optimize

        allowed = {
            "target",
            "target_triangles",
            "ratio",
            "mode",
            "preserve_uvs",
            "triangulate",
            "copy_name",
            "timeout_s",
        }
        unknown = set(params.keys()) - allowed
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown optimize.decimate params: {sorted(unknown)}")
        target = params.get("target")
        if not isinstance(target, str) or not target.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be an object name")
        for flag in ("preserve_uvs", "triangulate"):
            if flag in params and not isinstance(params[flag], bool):
                raise RpcError(ERR_INVALID_PARAMS, f"{flag!r} must be a boolean")
        kwargs = {key: params[key] for key in allowed - {"target", "timeout_s"} if key in params}
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_optimize.decimate_mesh(target, **kwargs)
            payload = blinder_optimize.rpc_view(result)
            payload["reports"] = self._drain_reports()
            return payload
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"optimize.decimate failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_optimize_remesh(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import optimize as blinder_optimize

        allowed = {
            "target",
            "voxel_size",
            "adaptivity",
            "smooth_normals",
            "project_uvs",
            "copy_name",
            "timeout_s",
        }
        unknown = set(params.keys()) - allowed
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown optimize.remesh params: {sorted(unknown)}")
        target = params.get("target")
        if not isinstance(target, str) or not target.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be an object name")
        for flag in ("smooth_normals", "project_uvs"):
            if flag in params and not isinstance(params[flag], bool):
                raise RpcError(ERR_INVALID_PARAMS, f"{flag!r} must be a boolean")
        kwargs = {key: params[key] for key in allowed - {"target", "timeout_s"} if key in params}
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_optimize.remesh_voxel(target, **kwargs)
            payload = blinder_optimize.rpc_view(result)
            payload["reports"] = self._drain_reports()
            return payload
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"optimize.remesh failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_optimize_lod_chain(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import optimize as blinder_optimize

        allowed = {
            "target",
            "ratios",
            "target_triangles",
            "prefix",
            "collection",
            "keep_source",
            "bake_normals",
            "bake_output_dir",
            "bake_resolution",
            "timeout_s",
        }
        unknown = set(params.keys()) - allowed
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown optimize.lod_chain params: {sorted(unknown)}")
        target = params.get("target")
        if not isinstance(target, str) or not target.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be an object name")
        for flag in ("keep_source", "bake_normals"):
            if flag in params and not isinstance(params[flag], bool):
                raise RpcError(ERR_INVALID_PARAMS, f"{flag!r} must be a boolean")
        kwargs = {key: params[key] for key in allowed - {"target", "timeout_s"} if key in params}
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_optimize.generate_lod_chain(target, **kwargs)
            payload = blinder_optimize.rpc_view(result)
            payload["reports"] = self._drain_reports()
            return payload
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"optimize.lod_chain failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_optimize_usd_lod(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import optimize as blinder_optimize

        allowed = {
            "target",
            "output_dir",
            "name",
            "ratios",
            "profile",
            "prim_path",
            "default_variant",
            "clean_temp_lods",
            "timeout_s",
        }
        unknown = set(params.keys()) - allowed
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown optimize.usd_lod params: {sorted(unknown)}")
        target = params.get("target")
        output_dir = params.get("output_dir")
        if not isinstance(target, str) or not target.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be an object name")
        if not isinstance(output_dir, str) or not output_dir.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'output_dir' must be a directory path")
        if "clean_temp_lods" in params and not isinstance(params["clean_temp_lods"], bool):
            raise RpcError(ERR_INVALID_PARAMS, "'clean_temp_lods' must be a boolean")
        kwargs = {key: params[key] for key in allowed - {"target", "output_dir", "timeout_s"} if key in params}
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_optimize.export_usd_lod_asset(target, output_dir, **kwargs)
            payload = blinder_optimize.rpc_view(result)
            payload["reports"] = self._drain_reports()
            return payload
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError, OSError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"optimize.usd_lod failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_optimize_gltf_lod(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import optimize as blinder_optimize

        allowed = {
            "target",
            "filepath",
            "ratios",
            "profile",
            "prefix",
            "bake_normals",
            "bake_output_dir",
            "bake_resolution",
            "timeout_s",
        }
        unknown = set(params.keys()) - allowed
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown optimize.gltf_lod params: {sorted(unknown)}")
        target = params.get("target")
        filepath = params.get("filepath")
        if not isinstance(target, str) or not target.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be an object name")
        if not isinstance(filepath, str) or not filepath.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'filepath' must be a GLB path")
        if "bake_normals" in params and not isinstance(params["bake_normals"], bool):
            raise RpcError(ERR_INVALID_PARAMS, "'bake_normals' must be a boolean")
        kwargs = {key: params[key] for key in allowed - {"target", "filepath", "timeout_s"} if key in params}
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_optimize.export_gltf_lod_asset(target, filepath, **kwargs)
            payload = blinder_optimize.rpc_view(result)
            payload["reports"] = self._drain_reports()
            return payload
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError, OSError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"optimize.gltf_lod failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _call_rig(
        self,
        method: str,
        fn: Any,
        params: dict[str, Any],
        known: set[str],
        optional: set[str],
    ) -> dict[str, Any]:
        unknown = set(params.keys()) - known - {"timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown {method} params: {sorted(unknown)}")
        kwargs = {key: params[key] for key in optional if key in params}
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = fn(**kwargs)
            if isinstance(result, dict):
                result = dict(result)
                result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"{method} failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_rig_create(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import rigging as blinder_rigging

        if not isinstance(params.get("name"), str) or not params["name"].strip():
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty armature name")
        if not isinstance(params.get("bones"), list) or not params["bones"]:
            raise RpcError(ERR_INVALID_PARAMS, "'bones' must be a non-empty list")
        return self._call_rig(
            "rig.create",
            lambda **kwargs: blinder_rigging.create_armature(params["name"], params["bones"], **kwargs),
            params,
            {"name", "bones", "location", "rotation", "collection", "replace"},
            {"location", "rotation", "collection", "replace"},
        )

    def _handle_rig_bind_rigid(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import rigging as blinder_rigging

        for key in ("mesh", "armature", "bone"):
            if not isinstance(params.get(key), str) or not params[key].strip():
                raise RpcError(ERR_INVALID_PARAMS, f"{key!r} must be a non-empty string")
        return self._call_rig(
            "rig.bind_rigid",
            lambda **kwargs: blinder_rigging.bind_rigid(params["mesh"], params["armature"], params["bone"], **kwargs),
            params,
            {"mesh", "armature", "bone", "method", "keep_transform"},
            {"method", "keep_transform"},
        )

    def _handle_rig_bind_skinned(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import rigging as blinder_rigging

        for key in ("mesh", "armature"):
            if not isinstance(params.get(key), str) or not params[key].strip():
                raise RpcError(ERR_INVALID_PARAMS, f"{key!r} must be a non-empty string")
        return self._call_rig(
            "rig.bind_skinned",
            lambda **kwargs: blinder_rigging.bind_skinned(params["mesh"], params["armature"], **kwargs),
            params,
            {"mesh", "armature", "method", "falloff", "max_influences", "weight_locks"},
            {"method", "falloff", "max_influences", "weight_locks"},
        )

    def _handle_rig_set_pose(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import rigging as blinder_rigging

        if not isinstance(params.get("armature"), str) or not params["armature"].strip():
            raise RpcError(ERR_INVALID_PARAMS, "'armature' must be a non-empty string")
        if not isinstance(params.get("poses"), dict) or not params["poses"]:
            raise RpcError(ERR_INVALID_PARAMS, "'poses' must be a non-empty dict")
        return self._call_rig(
            "rig.set_pose",
            lambda **kwargs: blinder_rigging.set_pose(params["armature"], params["poses"], **kwargs),
            params,
            {"armature", "poses", "frame", "interpolation"},
            {"frame", "interpolation"},
        )

    def _handle_rig_reset_pose(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import rigging as blinder_rigging

        if not isinstance(params.get("armature"), str) or not params["armature"].strip():
            raise RpcError(ERR_INVALID_PARAMS, "'armature' must be a non-empty string")
        return self._call_rig(
            "rig.reset_pose",
            lambda **_kwargs: blinder_rigging.reset_pose(params["armature"]),
            params,
            {"armature"},
            set(),
        )

    def _handle_rig_inspect(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import rigging as blinder_rigging

        if not isinstance(params.get("armature"), str) or not params["armature"].strip():
            raise RpcError(ERR_INVALID_PARAMS, "'armature' must be a non-empty string")
        return self._call_rig(
            "rig.inspect",
            lambda **_kwargs: blinder_rigging.inspect_rig(params["armature"]),
            params,
            {"armature"},
            set(),
        )

    def _handle_texture_make(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import textures as blinder_textures

        filepath = params.get("filepath")
        if not isinstance(filepath, str) or not filepath.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'filepath' must be a non-empty path")
        allowed = {
            "kind",
            "size",
            "seed",
            "minimum",
            "maximum",
            "cells",
            "octaves",
            "persistence",
            "warp",
            "tile_size",
            "grout",
            "variation",
            "threads",
            "thickness",
            "normal",
            "strength",
            "grayscale",
            "depth",
            "create_dirs",
        }
        unknown = set(params.keys()) - allowed - {"filepath", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown texture.make params: {sorted(unknown)}")
        if "create_dirs" in params and not isinstance(params["create_dirs"], bool):
            raise RpcError(ERR_INVALID_PARAMS, "'create_dirs' must be a boolean")
        if "grayscale" in params and not isinstance(params["grayscale"], bool):
            raise RpcError(ERR_INVALID_PARAMS, "'grayscale' must be a boolean")
        kwargs = {key: params[key] for key in params if key in allowed}
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_textures.make_texture(filepath, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"texture.make failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_texture_process(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import textures as blinder_textures

        output = params.get("output")
        if not isinstance(output, str) or not output.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'output' must be a non-empty path")
        action = params.get("action")
        if action not in ("height_to_normal", "levels", "orm", "seamless", "resize"):
            raise RpcError(
                ERR_INVALID_PARAMS,
                "'action' must be 'height_to_normal', 'levels', 'orm', 'seamless', or 'resize'",
            )
        allowed = {
            "filepath",
            "strength",
            "in_min",
            "in_max",
            "out_min",
            "out_max",
            "gamma",
            "occlusion",
            "roughness",
            "metallic",
            "occlusion_value",
            "roughness_value",
            "metallic_value",
            "width",
            "height",
            "margin",
            "grayscale",
            "depth",
            "create_dirs",
        }
        unknown = set(params.keys()) - allowed - {"output", "action", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown texture.process params: {sorted(unknown)}")
        for flag in ("grayscale", "create_dirs"):
            if flag in params and not isinstance(params[flag], bool):
                raise RpcError(ERR_INVALID_PARAMS, f"{flag!r} must be a boolean")
        kwargs = {key: params[key] for key in params if key in allowed}
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_textures.process_texture(kwargs.pop("filepath", ""), output, action=action, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"texture.process failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_mesh_edit(self, params: dict[str, Any]) -> dict[str, Any]:
        from .edit import EDIT_ACTIONS, edit_mesh

        name = params.get("name")
        if not isinstance(name, str) or not name.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty string")
        action = params.get("action")
        if action not in EDIT_ACTIONS:
            raise RpcError(ERR_INVALID_PARAMS, f"'action' must be one of {list(EDIT_ACTIONS)}")
        allowed = {
            "select",
            "distance",
            "thickness",
            "depth",
            "offset",
            "segments",
            "axis",
            "direction",
            "plane_co",
            "plane_no",
            "clear_outer",
            "clear_inner",
            "split_mode",
            "normal_angle_deg",
            "merge_dist",
            "dimensions",
            "max_size",
            "origin",
            "apply",
        }
        unknown = set(params.keys()) - allowed - {"name", "action", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown mesh.edit params: {sorted(unknown)}")
        kwargs = {key: params[key] for key in params if key in allowed}
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = edit_mesh(name, action, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"mesh.edit failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_mesh_remesh(self, params: dict[str, Any]) -> dict[str, Any]:
        from .remesh import remesh_quadriflow

        name = params.get("name")
        if not isinstance(name, str) or not name.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty mesh name")
        unknown = set(params.keys()) - {
            "name",
            "target_faces",
            "preserve_sharp",
            "seed",
            "density",
            "timeout_s",
        }
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown mesh.remesh params: {sorted(unknown)}")
        kwargs: dict[str, Any] = {}
        if "target_faces" in params:
            faces = params["target_faces"]
            if isinstance(faces, bool) or not isinstance(faces, int) or faces < 1:
                raise RpcError(ERR_INVALID_PARAMS, "'target_faces' must be an integer >= 1")
            kwargs["target_faces"] = faces
        if "preserve_sharp" in params:
            if not isinstance(params["preserve_sharp"], bool):
                raise RpcError(ERR_INVALID_PARAMS, "'preserve_sharp' must be a boolean")
            kwargs["preserve_sharp"] = params["preserve_sharp"]
        if "seed" in params:
            seed = params["seed"]
            if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
                raise RpcError(ERR_INVALID_PARAMS, "'seed' must be an integer >= 0")
            kwargs["seed"] = seed
        if "density" in params:
            density = params["density"]
            if not isinstance(density, str) or not density.strip():
                raise RpcError(
                    ERR_INVALID_PARAMS,
                    "'density' must be a non-empty vertex group or POINT float attribute name",
                )
            kwargs["density"] = density
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = remesh_quadriflow(name, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"mesh.remesh failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_cloth_drape(self, params: dict[str, Any]) -> dict[str, Any]:
        from .cloth import cloth_drape

        collider = params.get("collider")
        if not isinstance(collider, str) or not collider.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'collider' must be a non-empty mesh name")
        unknown = set(params.keys()) - {"collider", "cloth", "frames", "resolution", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown cloth.drape params: {sorted(unknown)}")
        kwargs: dict[str, Any] = {}
        if "cloth" in params:
            kwargs["cloth"] = params["cloth"]
        if "frames" in params:
            kwargs["frames"] = params["frames"]
        if "resolution" in params:
            kwargs["resolution"] = params["resolution"]
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = cloth_drape(collider, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"cloth.drape failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_rigidbody_bake(self, params: dict[str, Any]) -> dict[str, Any]:
        from .rigidbody import rigidbody_bake

        name = params.get("name")
        bodies = params.get("bodies")
        if bodies is None and (not isinstance(name, str) or not name.strip()):
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty mesh name")
        if bodies is not None and name:
            raise RpcError(ERR_INVALID_PARAMS, "pass either 'name' or 'bodies'")
        unknown = set(params.keys()) - {
            "name", "collider", "frames", "shape", "bodies", "colliders",
            "frame_start", "frame_end", "shapes", "releases", "overlap",
            "keep_floor", "timeout_s", "substeps_per_frame", "solver_iterations",
        }
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown rigidbody.bake params: {sorted(unknown)}")
        kwargs: dict[str, Any] = {}
        for key in (
            "collider", "frames", "shape", "bodies", "colliders", "frame_start",
            "frame_end", "shapes", "releases", "overlap", "keep_floor",
            "substeps_per_frame", "solver_iterations",
        ):
            if key in params:
                kwargs[key] = params[key]
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = rigidbody_bake(name, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, ValueError, TypeError, RuntimeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"rigidbody.bake failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_surface_wrap(self, params: dict[str, Any]) -> dict[str, Any]:
        from .wrap import wrap_on_surface

        target = params.get("target")
        if not isinstance(target, str) or not target.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be a non-empty mesh name")
        unknown = set(params.keys()) - {
            "target",
            "text",
            "source",
            "name",
            "method",
            "offset",
            "text_size",
            "timeout_s",
        }
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown surface.wrap params: {sorted(unknown)}")
        kwargs = {
            key: params[key]
            for key in ("text", "source", "name", "method", "offset", "text_size")
            if key in params
        }
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = wrap_on_surface(target, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError, RuntimeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"surface.wrap failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_paint_sample(self, params: dict[str, Any]) -> dict[str, Any]:
        from .paint import sample_paint

        filepath = params.get("filepath")
        if not isinstance(filepath, str) or not filepath.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'filepath' must be a non-empty image path")
        unknown = set(params.keys()) - {"filepath", "material", "roughness", "target", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown paint.sample params: {sorted(unknown)}")
        kwargs = {
            key: params[key]
            for key in ("material", "roughness", "target")
            if key in params
        }
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = sample_paint(filepath, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, KeyError, ValueError, TypeError, RuntimeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"paint.sample failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_mesh_fracture(self, params: dict[str, Any]) -> dict[str, Any]:
        from .fracture import fracture_mesh

        name = params.get("name")
        if not isinstance(name, str) or not name.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty mesh name")
        unknown = set(params.keys()) - {"name", "count", "seed", "seeds", "cut_material", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown mesh.fracture params: {sorted(unknown)}")
        kwargs: dict[str, Any] = {}
        if "count" in params:
            kwargs["count"] = params["count"]
        if "seed" in params:
            kwargs["seed"] = params["seed"]
        if "seeds" in params:
            kwargs["seeds"] = params["seeds"]
        if "cut_material" in params:
            kwargs["cut_material"] = params["cut_material"]
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = fracture_mesh(name, **kwargs)
            # Keep the MCP payload short when a call asks for up to 1,000 pieces.
            result["pieces"] = [{"name": piece["name"]} for piece in result.get("pieces", [])]
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"mesh.fracture failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _run_groom(
        self,
        params: dict[str, Any],
        allowed: set[str] | frozenset[str],
        label: str,
        invoke: Any,
    ) -> dict[str, Any]:
        unknown = set(params.keys()) - allowed
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown {label} params: {sorted(unknown)}")
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = invoke(params)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, ValueError, TypeError, KeyError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"{label} failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_groom_create(self, params: dict[str, Any]) -> dict[str, Any]:
        from .groom import CREATE_PARAM_KEYS, groom_from_rpc

        return self._run_groom(params, CREATE_PARAM_KEYS, "groom.create", groom_from_rpc)

    def _handle_groom_update(self, params: dict[str, Any]) -> dict[str, Any]:
        from .groom import UPDATE_PARAM_KEYS, groom_update_from_rpc

        return self._run_groom(params, UPDATE_PARAM_KEYS, "groom.update", groom_update_from_rpc)

    def _handle_groom_guides(self, params: dict[str, Any]) -> dict[str, Any]:
        from .groom import GUIDES_PARAM_KEYS, groom_guides_from_rpc

        return self._run_groom(params, GUIDES_PARAM_KEYS, "groom.guides", groom_guides_from_rpc)

    def _handle_groom_cards(self, params: dict[str, Any]) -> dict[str, Any]:
        from .groom import hair_cards

        name = params.get("name")
        atlas_path = params.get("atlas_path")
        if not isinstance(name, str) or not name.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty curves object name")
        if not isinstance(atlas_path, str) or not atlas_path.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'atlas_path' must be a non-empty file path")
        unknown = set(params.keys()) - {"name", "width", "atlas_path", "card_name", "lod_levels", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown groom.cards params: {sorted(unknown)}")
        kwargs: dict[str, Any] = {"atlas_path": atlas_path}
        if "width" in params:
            kwargs["width"] = params["width"]
        if "lod_levels" in params:
            kwargs["lod_levels"] = params["lod_levels"]
        if "card_name" in params:
            card_name = params["card_name"]
            if not isinstance(card_name, str) or not card_name.strip():
                raise RpcError(ERR_INVALID_PARAMS, "'card_name' must be a non-empty string")
            kwargs["card_name"] = card_name
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = hair_cards(name, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"groom.cards failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_groom_shells(self, params: dict[str, Any]) -> dict[str, Any]:
        from .groom import fur_shells

        name = params.get("name")
        atlas_path = params.get("atlas_path")
        if not isinstance(name, str) or not name.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty mesh or curves object name")
        if not isinstance(atlas_path, str) or not atlas_path.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'atlas_path' must be a non-empty file path")
        unknown = set(params.keys()) - {"name", "layers", "thickness", "atlas_path", "shell_name", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown groom.shells params: {sorted(unknown)}")
        kwargs: dict[str, Any] = {"atlas_path": atlas_path}
        if "layers" in params:
            kwargs["layers"] = params["layers"]
        if "thickness" in params:
            kwargs["thickness"] = params["thickness"]
        if "shell_name" in params:
            shell_name = params["shell_name"]
            if not isinstance(shell_name, str) or not shell_name.strip():
                raise RpcError(ERR_INVALID_PARAMS, "'shell_name' must be a non-empty string")
            kwargs["shell_name"] = shell_name
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = fur_shells(name, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"groom.shells failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_collision_proxy(self, params: dict[str, Any]) -> dict[str, Any]:
        from .collision import make_collision_proxies

        name = params.get("name")
        if not isinstance(name, str) or not name.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty string")
        kinds = params.get("kinds")
        if kinds is not None and (
            not isinstance(kinds, list) or not kinds or not all(isinstance(item, str) for item in kinds)
        ):
            raise RpcError(ERR_INVALID_PARAMS, "'kinds' must be a non-empty list of strings")
        unknown = set(params.keys()) - {
            "name", "kinds", "max_hulls", "threshold", "seed", "bind", "release_frame", "timeout_s",
        }
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown collision.proxy params: {sorted(unknown)}")
        kwargs: dict[str, Any] = {}
        if "max_hulls" in params:
            kwargs["max_hulls"] = params["max_hulls"]
        if "threshold" in params:
            kwargs["threshold"] = params["threshold"]
        if "seed" in params:
            kwargs["seed"] = params["seed"]
        if "bind" in params:
            kwargs["bind"] = params["bind"]
        if "release_frame" in params:
            kwargs["release_frame"] = params["release_frame"]
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = make_collision_proxies(name, kinds, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"collision.proxy failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_shape_key(self, params: dict[str, Any]) -> dict[str, Any]:
        from .shape_keys import edit_shape_key

        name = params.get("name")
        if not isinstance(name, str) or not name.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty mesh name")
        action = params.get("action")
        if action not in ("add", "set"):
            raise RpcError(ERR_INVALID_PARAMS, "'action' must be 'add' or 'set'")
        key_name = params.get("shape_key")
        if not isinstance(key_name, str) or not key_name.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'shape_key' must be a non-empty string")
        unknown = set(params.keys()) - {"name", "action", "shape_key", "value", "positions", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown shape.key params: {sorted(unknown)}")
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = edit_shape_key(
                    name,
                    action,
                    name=key_name,
                    value=params.get("value"),
                    positions=params.get("positions"),
                )
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"shape.key failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_bake_geometry(self, params: dict[str, Any]) -> dict[str, Any]:
        from .bake import bake_geometry

        name = params.get("name")
        if not isinstance(name, str) or not name.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty string")
        destination = params.get("destination", "vertex_color")
        if destination not in ("vertex_color", "image"):
            raise RpcError(ERR_INVALID_PARAMS, "'destination' must be 'vertex_color' or 'image'")
        unknown = set(params.keys()) - {"name", "maps", "destination", "output_dir", "width", "height", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown bake.geometry params: {sorted(unknown)}")
        kwargs = {key: params[key] for key in ("maps", "output_dir", "width", "height") if key in params}
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = bake_geometry(name, destination=destination, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (FileNotFoundError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"bake.geometry failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_mesh_set_normals(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        if not isinstance(name, str) or not name.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty string")
        mode = params.get("mode")
        if mode not in ("smooth", "flat", "angle"):
            raise RpcError(ERR_INVALID_PARAMS, "'mode' must be 'smooth', 'flat', or 'angle'")
        unknown = set(params.keys()) - {"name", "mode", "angle_deg", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown mesh.set_normals params: {sorted(unknown)}")
        if mode == "angle" and "angle_deg" not in params:
            raise RpcError(ERR_INVALID_PARAMS, "mode 'angle' requires 'angle_deg'")
        if mode != "angle" and "angle_deg" in params:
            raise RpcError(ERR_INVALID_PARAMS, "'angle_deg' is only used when mode is 'angle'")
        kwargs: dict[str, Any] = {"mode": mode}
        if "angle_deg" in params:
            angle = params["angle_deg"]
            if isinstance(angle, bool) or not isinstance(angle, (int, float)):
                raise RpcError(ERR_INVALID_PARAMS, "'angle_deg' must be a number of degrees")
            kwargs["angle_deg"] = float(angle)
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder.set_normals(name, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"mesh.set_normals failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_boolean_apply(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import boolean as blinder_boolean

        if not isinstance(params.get("target"), str) or not params["target"].strip():
            raise RpcError(ERR_INVALID_PARAMS, "'target' must be a non-empty string")
        cutters = params.get("cutters")
        if isinstance(cutters, str):
            cutters = [cutters]
        if (
            not isinstance(cutters, list)
            or not cutters
            or not all(isinstance(name, str) and name.strip() for name in cutters)
        ):
            raise RpcError(ERR_INVALID_PARAMS, "'cutters' must be a non-empty string or list of strings")
        allowed = {
            "operation",
            "solver",
            "delete_cutters",
            "hide_cutters",
            "hole_tolerant",
            "use_self",
        }
        unknown = set(params.keys()) - allowed - {"target", "cutters", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown boolean.apply params: {sorted(unknown)}")
        for flag in ("delete_cutters", "hide_cutters", "hole_tolerant", "use_self"):
            if flag in params and not isinstance(params[flag], bool):
                raise RpcError(ERR_INVALID_PARAMS, f"{flag!r} must be a boolean")
        kwargs = {key: params[key] for key in params if key in allowed}
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_boolean.mesh_boolean(params["target"], cutters, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"boolean.apply failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_report_generate(self, params: dict[str, Any]) -> dict[str, Any]:
        from . import report as blinder_report

        output_html = params.get("output_html")
        if not isinstance(output_html, str) or not output_html.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'output_html' must be a non-empty file path")
        allowed = {
            "title",
            "targets",
            "qa_preset",
            "ground_z",
            "resolution",
            "samples",
            "include_turntable",
            "turntable_frames",
            "include_diagnostics",
            "include_scene_ir",
            "lighting_preset",
            "create_dirs",
        }
        unknown = set(params.keys()) - allowed - {"output_html", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown report.generate params: {sorted(unknown)}")
        kwargs = {key: params[key] for key in params if key in allowed}
        if "resolution" in kwargs:
            self._coerce_resolution(kwargs["resolution"])
            kwargs["resolution"] = (int(kwargs["resolution"][0]), int(kwargs["resolution"][1]))
        if "samples" in kwargs:
            self._coerce_samples(kwargs["samples"])
        if "turntable_frames" in kwargs:
            frames = kwargs["turntable_frames"]
            if isinstance(frames, bool) or not isinstance(frames, int) or frames < 1 or frames > 1024:
                raise RpcError(ERR_INVALID_PARAMS, "'turntable_frames' must be an integer in [1..1024]")
        if "ground_z" in kwargs:
            ground_z = kwargs["ground_z"]
            if isinstance(ground_z, bool) or not isinstance(ground_z, (int, float)):
                raise RpcError(ERR_INVALID_PARAMS, "'ground_z' must be a finite number")
        for flag in ("include_turntable", "include_diagnostics", "include_scene_ir", "create_dirs"):
            if flag in kwargs and not isinstance(kwargs[flag], bool):
                raise RpcError(ERR_INVALID_PARAMS, f"{flag!r} must be a boolean")
        if "title" in kwargs and kwargs["title"] is not None and not isinstance(kwargs["title"], str):
            raise RpcError(ERR_INVALID_PARAMS, "'title' must be a string or null")
        if "lighting_preset" in kwargs and kwargs["lighting_preset"] is not None and not isinstance(kwargs["lighting_preset"], str):
            raise RpcError(ERR_INVALID_PARAMS, "'lighting_preset' must be a string or null")
        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        try:
            with self._timeout_guard(timeout_s):
                result = blinder_report.generate_qa_report(output_html, **kwargs)
            result["reports"] = self._drain_reports()
            return result
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc), {"reports": self._drain_reports()}) from exc
        except (KeyError, ValueError, TypeError, OSError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc), {"reports": self._drain_reports()}) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"report.generate failed: {exc}", {"reports": self._drain_reports()}) from exc

    def _handle_python_exec(self, params: dict[str, Any]) -> dict[str, Any]:
        """Run a script in this process. A failing script returns a traceback and does not stop the worker.

        This is not `op.call`: that path only invokes operators. The timeout guard and
        stdout/stderr capture match that handler.
        """
        if not self.config.python_enabled:
            raise RpcError(ERR_INVALID_PARAMS, "Python execution is disabled")
        code = params.get("code")
        if not isinstance(code, str) or not code.strip():
            raise RpcError(ERR_INVALID_PARAMS, "'code' must be a non-empty string")
        unknown = set(params.keys()) - {"code", "timeout_s"}
        if unknown:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown python.exec params: {sorted(unknown)}")

        timeout_s = self._effective_timeout(params)
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        # `blinder` is the runtime module (data, ops, types) and the agent API package.
        namespace: dict[str, Any] = {"__name__": "__main__", "blinder": blinder}
        start = time.monotonic()
        try:
            with (
                contextlib.redirect_stdout(stdout_buf),
                contextlib.redirect_stderr(stderr_buf),
                self._timeout_guard(timeout_s),
            ):
                exec(compile(code, "<blinder_run_python>", "exec"), namespace, namespace)
        except RequestTimeoutError as exc:
            duration_ms = round((time.monotonic() - start) * 1000.0, 3)
            raise RpcError(
                ERR_TIMEOUT,
                str(exc),
                {
                    "stdout": stdout_buf.getvalue(),
                    "stderr": stderr_buf.getvalue(),
                    "duration_ms": duration_ms,
                },
            ) from exc
        except (Exception, SystemExit) as exc:
            return {
                "ok": False,
                "stdout": stdout_buf.getvalue(),
                "stderr": stderr_buf.getvalue(),
                "result": None,
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
                "duration_ms": round((time.monotonic() - start) * 1000.0, 3),
            }

        result = namespace["result"] if "result" in namespace else None
        return {
            "ok": True,
            "stdout": stdout_buf.getvalue(),
            "stderr": stderr_buf.getvalue(),
            "result": to_jsonable(result),
            "error": None,
            "traceback": None,
            "duration_ms": round((time.monotonic() - start) * 1000.0, 3),
        }

    def _handle_shutdown(self, _params: dict[str, Any]) -> dict[str, Any]:
        self.shutdown_requested = True
        return {"shutting_down": True, "request_count": self.request_count}

    def _run_production(self, operation, params):
        from .qa import AssetValidationError

        timeout_s = self._effective_timeout(params)
        self._drain_reports()
        self._raise_if_cancelled()
        try:
            with self._timeout_guard(timeout_s):
                kwargs = {key: value for key, value in params.items() if key != "timeout_s"}
                result = operation.invoke(kwargs, self)
                self._raise_if_cancelled()
            result["reports"] = self._drain_reports()
            return result
        except RpcError:
            raise
        except AssetValidationError as exc:
            raise RpcError(ERR_VALIDATION, str(exc), {"qa": exc.report}) from exc
        except RequestTimeoutError as exc:
            raise RpcError(ERR_TIMEOUT, str(exc)) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
        except Exception as exc:
            raise RpcError(ERR_EXECUTION, f"{operation.method} failed: {exc}") from exc

    def dispatch(self, method: str, params: dict[str, Any]) -> Any:
        self.request_count += 1
        self.reports_truncated = False
        self._raise_if_cancelled()
        if method in production.METHODS:
            result = self._run_production(production.METHODS[method], params)
            self._raise_if_cancelled()
            return self._attach_truncated_flag(result)
        handlers = {
            "ping": self._handle_ping,
            "info": self._handle_info,
            "op.call": self._handle_op_call,
            "python.exec": self._handle_python_exec,
            "scene.summary": self._handle_scene_summary,
            "scene.inspect": self._handle_scene_inspect,
            "scene.reset": self._handle_scene_reset,
            "scene.import_asset": self._handle_scene_import_asset,
            "scene_ir.compile": self._handle_scene_ir_compile,
            "scene_ir.extract": self._handle_scene_ir_extract,
            "scene_ir.save": self._handle_scene_ir_save,
            "scene_ir.load": self._handle_scene_ir_load,
            "scene_ir.patch": self._handle_scene_ir_patch,
            "usd.inspect": self._handle_usd_inspect,
            "usd.compose": self._handle_usd_compose,
            "usd.variant_set": self._handle_usd_variant_set,
            "usd.material_override": self._handle_usd_material_override,
            "anim.set_keyframes": self._handle_anim_set_keyframes,
            "anim.set_frame": self._handle_anim_set_frame,
            "anim.turntable": self._handle_anim_turntable,
            "anim.render_turntable": self._handle_anim_render_turntable,
            "anim.clear": self._handle_anim_clear,
            "inspect.mesh": self._handle_inspect_mesh,
            "inspect.scene": self._handle_inspect_scene,
            "spatial.intersections": self._handle_spatial_intersections,
            "spatial.grounding": self._handle_spatial_grounding,
            "spatial.snap_to_ground": self._handle_spatial_snap_to_ground,
            "spatial.place_on_top": self._handle_spatial_place_on_top,
            "spatial.align": self._handle_spatial_align,
            "spatial.raycast": self._handle_spatial_raycast,
            "nodes.presets": self._handle_nodes_presets,
            "nodes.build_shader": self._handle_nodes_build_shader,
            "nodes.create_material_preset": self._handle_nodes_create_material_preset,
            "nodes.build_geometry": self._handle_nodes_build_geometry,
            "nodes.set_inputs": self._handle_nodes_set_inputs,
            "nodes.inspect": self._handle_nodes_inspect,
            "nodes.patch": self._handle_nodes_patch,
            "introspect.api": self._handle_introspect_api,
            "introspect.operator": self._handle_introspect_operator,
            "introspect.rna": self._handle_introspect_rna,
            "introspect.nodes": self._handle_introspect_nodes,
            "introspect.scene_ir": self._handle_introspect_scene_ir,
            "qa.validate": self._handle_qa_validate,
            "export.profiles": self._handle_export_profiles,
            "export.asset": self._handle_export_asset,
            "render.probe": self._handle_render_probe,
            "render.view": self._handle_render_view,
            "render.video": self._handle_render_video,
            "render.multiview": self._handle_render_multiview,
            "lighting.presets": self._handle_lighting_presets,
            "lighting.setup": self._handle_lighting_setup,
            "lighting.clear": self._handle_lighting_clear,
            "bake.pbr": self._handle_bake_pbr,
            "textures.bake_material": self._handle_textures_bake_material,
            "textures.bake_scene": self._handle_textures_bake_scene,
            "textures.inspect": self._handle_textures_inspect,
            "generators.catalog": self._handle_generators_catalog,
            "generators.generate": self._handle_generators_generate,
            "generators.scatter": self._handle_generators_scatter,
            "optimize.repair": self._handle_optimize_repair,
            "uv.apply": self._handle_uv_apply,
            "optimize.cleanup": self._handle_optimize_cleanup,
            "optimize.decimate": self._handle_optimize_decimate,
            "optimize.remesh": self._handle_optimize_remesh,
            "optimize.lod_chain": self._handle_optimize_lod_chain,
            "optimize.usd_lod": self._handle_optimize_usd_lod,
            "optimize.gltf_lod": self._handle_optimize_gltf_lod,
            "rig.create": self._handle_rig_create,
            "rig.bind_rigid": self._handle_rig_bind_rigid,
            "rig.bind_skinned": self._handle_rig_bind_skinned,
            "rig.set_pose": self._handle_rig_set_pose,
            "rig.reset_pose": self._handle_rig_reset_pose,
            "rig.inspect": self._handle_rig_inspect,
            "checkpoint.create": self._handle_checkpoint_create,
            "checkpoint.list": self._handle_checkpoint_list,
            "checkpoint.restore": self._handle_checkpoint_restore,
            "boolean.apply": self._handle_boolean_apply,
            "mesh.set_normals": self._handle_mesh_set_normals,
            "mesh.edit": self._handle_mesh_edit,
            "collision.proxy": self._handle_collision_proxy,
            "mesh.remesh": self._handle_mesh_remesh,
            "cloth.drape": self._handle_cloth_drape,
            "rigidbody.bake": self._handle_rigidbody_bake,
            "surface.wrap": self._handle_surface_wrap,
            "paint.sample": self._handle_paint_sample,
            "mesh.fracture": self._handle_mesh_fracture,
            "groom.create": self._handle_groom_create,
            "groom.update": self._handle_groom_update,
            "groom.guides": self._handle_groom_guides,
            "groom.cards": self._handle_groom_cards,
            "groom.shells": self._handle_groom_shells,
            "shape.key": self._handle_shape_key,
            "bake.geometry": self._handle_bake_geometry,
            "texture.make": self._handle_texture_make,
            "texture.process": self._handle_texture_process,
            "reference.register": self._handle_reference_register,
            "report.generate": self._handle_report_generate,
            "shutdown": self._handle_shutdown,
        }
        handler = handlers.get(method)
        if handler is None:
            raise RpcError(ERR_METHOD_NOT_FOUND, f"Unknown method: {method!r}")
        try:
            result = handler(params)
        except RpcError as exc:
            if self.reports_truncated and isinstance(exc.data, dict):
                data = dict(exc.data)
                data["truncated"] = True
                raise RpcError(exc.code, exc.message, data) from exc
            raise
        self._raise_if_cancelled()
        return self._attach_truncated_flag(result)
