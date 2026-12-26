# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Main-thread MCP job queue for Streamable HTTP session concurrency.

HTTP handler threads accept requests and record jobs. The Blinder main thread
drains the queue and runs `blinder.data` / Cycles work. Status snapshots never
touch the scene, so a second client can poll while a render, bake, or solve
is running.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from typing import Any, Callable

JOB_STATUSES = ("queued", "running", "done", "failed")
_MAX_JOBS = 128
SESSION_POLL_TOOLS = frozenset({"blinder_session_jobs"})


class SessionJob:
    """One queued MCP HTTP request."""

    def __init__(
        self,
        *,
        raw_line: str,
        method: str | None,
        tool: str | None,
        wants_sse: bool,
        writer: Any,
        initializing: bool,
        is_notification: bool,
    ) -> None:
        self.job_id = uuid.uuid4().hex
        self.raw_line = raw_line
        self.method = method
        self.tool = tool
        self.wants_sse = wants_sse
        self.writer = writer
        self.initializing = initializing
        self.is_notification = is_notification
        self.status = "queued"
        self.progress = 0.0
        self.message = "queued"
        self.created_at = time.time()
        self.started_at: float | None = None
        self.finished_at: float | None = None
        self.response: str | None = None
        self.error: str | None = None
        self.session_id: str | None = None
        self._done = threading.Event()

    def snapshot(self, *, include_result: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "job_id": self.job_id,
            "status": self.status,
            "progress": self.progress,
            "message": self.message,
            "method": self.method,
            "tool": self.tool,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error": self.error,
        }
        if include_result and self.status in ("done", "failed"):
            payload["response"] = self.response
        return payload

    def wait(self, timeout: float | None = None) -> bool:
        return self._done.wait(timeout)

    def mark_done(self) -> None:
        self._done.set()


class SessionQueue:
    """Thread-safe job store. Scene work runs only inside `run_one`."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: list[SessionJob] = []
        self._jobs: OrderedDict[str, SessionJob] = OrderedDict()
        self._current: SessionJob | None = None
        self._wake = threading.Event()

    def reset(self) -> None:
        with self._lock:
            for job in list(self._jobs.values()):
                if job.status in ("queued", "running"):
                    job.status = "failed"
                    job.error = "queue reset"
                    job.finished_at = time.time()
                    job.mark_done()
            self._pending.clear()
            self._jobs.clear()
            self._current = None
            self._wake.clear()

    def submit(self, job: SessionJob) -> SessionJob:
        with self._lock:
            self._jobs[job.job_id] = job
            self._pending.append(job)
            while len(self._jobs) > _MAX_JOBS:
                oldest_id, oldest = next(iter(self._jobs.items()))
                if oldest.status in ("queued", "running"):
                    break
                self._jobs.pop(oldest_id, None)
            self._wake.set()
        return job

    def get(self, job_id: str) -> SessionJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def snapshot(self, job_id: str | None = None, *, include_result: bool = False) -> dict[str, Any]:
        with self._lock:
            current = self._current.snapshot() if self._current is not None else None
            queued = [job.snapshot() for job in self._pending]
            if job_id:
                job = self._jobs.get(job_id)
                if job is None:
                    return {
                        "ok": False,
                        "error": f"unknown job_id {job_id!r}",
                        "current": current,
                    }
                return {
                    "ok": True,
                    "job": job.snapshot(include_result=include_result),
                    "current": current,
                    "queued": len(self._pending),
                }
            jobs = [job.snapshot() for job in self._jobs.values()]
            return {
                "ok": True,
                "current": current,
                "queued": queued,
                "jobs": jobs,
                "counts": {
                    "queued": sum(1 for job in self._jobs.values() if job.status == "queued"),
                    "running": sum(1 for job in self._jobs.values() if job.status == "running"),
                    "done": sum(1 for job in self._jobs.values() if job.status == "done"),
                    "failed": sum(1 for job in self._jobs.values() if job.status == "failed"),
                },
            }

    def run_one(self, processor: Callable[[SessionJob], None], timeout: float = 0.5) -> bool:
        """Run the next queued job on the caller thread. Returns True if a job ran."""
        job: SessionJob | None = None
        with self._lock:
            if self._pending:
                job = self._pending.pop(0)
                self._current = job
                job.status = "running"
                job.progress = 0.0
                job.message = job.tool or job.method or "running"
                job.started_at = time.time()
            elif not self._pending:
                self._wake.clear()
        if job is None:
            self._wake.wait(timeout)
            return False
        try:
            processor(job)
            if job.status == "running":
                job.status = "done"
                job.progress = 1.0
                job.message = "done"
        except Exception as exc:
            job.status = "failed"
            job.error = f"{type(exc).__name__}: {exc}"
            job.message = "failed"
            if job.response is None:
                job.response = None
        finally:
            job.finished_at = time.time()
            job.mark_done()
            with self._lock:
                if self._current is job:
                    self._current = None
        return True

    def fail_pending(self, reason: str) -> None:
        with self._lock:
            pending = list(self._pending)
            self._pending.clear()
            current = self._current
        for job in pending:
            job.status = "failed"
            job.error = reason
            job.message = "failed"
            job.finished_at = time.time()
            job.mark_done()
        if current is not None and current.status == "running":
            current.message = reason


SESSION_QUEUE = SessionQueue()


def status(job_id: str | None = None, include_result: bool = False) -> dict[str, Any]:
    """Return queue or job status. Safe to call off the scene thread."""
    if job_id is not None and (not isinstance(job_id, str) or not job_id):
        return {"ok": False, "error": "job_id must be a non-empty string"}
    if not isinstance(include_result, bool):
        return {"ok": False, "error": "include_result must be a boolean"}
    return SESSION_QUEUE.snapshot(job_id, include_result=include_result)


def tool_name_from_rpc(payload: dict[str, Any] | None) -> str | None:
    if not isinstance(payload, dict):
        return None
    if payload.get("method") != "tools/call":
        return None
    params = payload.get("params")
    if not isinstance(params, dict):
        return None
    name = params.get("name")
    if name == "blinder_invoke":
        arguments = params.get("arguments")
        if isinstance(arguments, dict) and isinstance(arguments.get("operation"), str):
            return arguments.get("operation")
    return name if isinstance(name, str) else None


def is_session_poll_request(payload: dict[str, Any] | None) -> bool:
    return tool_name_from_rpc(payload) in SESSION_POLL_TOOLS
