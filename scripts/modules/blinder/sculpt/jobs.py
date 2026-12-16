# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``blinder_sculpt_job``: status, cancel, and result for a helper run.

``blinder_sculpt`` with ``async`` true submits smooth, detail_smooth,
inflate, and fit_silhouette through ``ProviderPool`` and returns ``job_id`` without writing the
mesh. ``result`` commits on the calling thread, which is the scene thread,
and only when the base float32 positions still match. A mismatch is
``EPOCH_MISMATCH``. The synchronous helper path still reports ``BASE_CHANGED``.

``status`` and ``cancel`` do not write. A second ``result`` returns the stored
report and does not apply the displacement again. cpu, and auto with no
accelerator, never create one of these jobs.

``fit_silhouette`` keeps the helper positions until ``result``. That call
re-scores them with ``project_silhouette``, restores the float32 it found,
and only then commits. A changed base is ``EPOCH_MISMATCH`` before that
re-score, so the mesh is not written.
"""

from __future__ import annotations

import copy
import time
import uuid

import numpy as np

from . import accel
from .guards import clamp_foldovers, hold_vertices, limit_displacement
from .ops import apply_op
from .regions import InputError
from .run import (
    _checkpoint_name,
    _hash_positions,
    _read_f32,
    _stats,
    _want_checkpoint,
    _weights,
    _write_result,
)
from .stats import step_max
from .symmetry import mirror_motion, refresh_after

DESCRIPTION = (
    "Status, cancel, and result for an asynchronous blinder_sculpt helper run. "
    "blinder_sculpt with async true returns job_id when smooth, detail_smooth, inflate, or fit_silhouette "
    "runs on the sculpt_accel helper (device cuda, mps, or auto when /etc/blinder/sculpt_accel.json "
    "is configured). The mesh stays bit-equal to the start until result. "
    "cpu, and auto with no accelerator, stay synchronous and do not return a job_id. "
    "action status reports state, queued_ms, and lease, and does not write the mesh. "
    "action cancel leaves positions bit-equal to the start. "
    "action result commits on the scene thread only when the base hash still matches. "
    "A changed base is EPOCH_MISMATCH, the message names that hash, and the mesh is not written. "
    "A second result returns the same report and does not apply the displacement again. "
    "The helper takes the provider pool's single GPU lease and does not run beside another GPU job. "
    "Unknown actions and unknown keys are INVALID_PARAM and list the valid values. "
    "Valid actions: status, cancel, result. Valid keys: job_id, action."
)

_ACTIONS = ("status", "cancel", "result")
_KEYS = ("job_id", "action")
_JOBS: dict[str, "_Job"] = {}


class _Live:
    def __init__(self, pending, spec, weights, index, op_started, path):
        self.pending = pending
        self.spec = spec
        self.weights = weights
        self.index = index
        self.op_started = op_started
        self.path = path


class _Job:
    def __init__(self, **fields):
        self.job_id = uuid.uuid4().hex
        self.worker = fields["worker"]
        self.pool = fields["pool"]
        self.obj = fields["obj"]
        self.ops = fields["ops"]
        self.mesh = fields["mesh"]
        self.original = np.array(fields["original"], dtype=np.float64, copy=True)
        self.current = self.original.copy()
        self.start_f32 = np.array(fields["start_f32"], dtype=np.float32, copy=True)
        self.base_hash = _hash_positions(self.original)
        self.hardware = fields["hardware"]
        self.warnings = [dict(item) for item in fields["warnings"]]
        self.keep_out = fields["keep_out"]
        self.max_m = fields["max_m"]
        self.held = fields["held"]
        self.mirrored = fields["mirrored"]
        self.dry_run = fields["dry_run"]
        self.checkpoint = fields["checkpoint"]
        self.request_id = fields["request_id"]
        self.seed = fields["seed"]
        self.layer_name = fields["layer_name"]
        self.editing = fields["editing"]
        origin = fields["origin_f32"]
        self.origin_f32 = None if origin is None else np.array(origin, dtype=np.float32, copy=True)
        self.on_error = fields["on_error"]
        self.started = fields["started"]
        self.index = 0
        self.pending: _Live | None = None
        self.per_op = []
        self.tripped = []
        self.limited_total = 0
        self.queued_ms = 0
        self.accel_ran = False
        self.cancelled = False
        self.failed = None
        self.finished = False
        self.report = None
        self.fit_hold = None


def _release_pending(job: _Job) -> None:
    live = job.pending
    if live is None or live.pending is None:
        job.pending = None
        return
    report = job.pool.status(live.pending.job_id)
    if report.get("state") not in ("queued", "running"):
        accel.release_op(live.pending)
        job.pending = None


def _skip(job: _Job, exc: InputError, index: int, name, op_started: float) -> str:
    if job.on_error == "skip_op" and exc.code == "REGION_EMPTY":
        job.warnings.append({"code": exc.code, "message": exc.message, "path": exc.path})
        job.per_op.append({
            "index": index,
            "op": name if isinstance(name, str) else "",
            "elapsed_ms": int(round((time.perf_counter() - op_started) * 1000)),
            "verts_affected": 0,
            "max_disp_m": 0.0,
            "skipped": True,
            "warnings": [{"code": exc.code, "message": exc.message}],
        })
        job.index = index + 1
        return "continue"
    job.failed = exc.as_dict()
    return "stop"


def _accept(job: _Job, proposed, warning, info, live: _Live) -> None:
    proposed, limited = limit_displacement(job.original, proposed, job.max_m)
    job.limited_total += limited
    proposed, scale = clamp_foldovers(job.original, job.current, proposed, job.mesh.triangles)
    proposed = hold_vertices(job.original, proposed, job.held)
    if job.mirrored is not None:
        proposed = mirror_motion(job.current, proposed, live.weights, job.mirrored)
    if scale < 1.0 - 1e-6:
        job.tripped.append({
            "guard": "foldover",
            "detail": f"ops[{live.index}] scaled the step to {scale:.6f} to avoid new foldovers.",
            "action": "clamped",
        })
    path = live.path
    if warning is not None:
        job.warnings.append({"path": path, **warning})
    entry = {
        "index": live.index,
        "op": live.spec["op"],
        "elapsed_ms": int(round((time.perf_counter() - live.op_started) * 1000)),
        "verts_affected": int(np.count_nonzero(live.weights > 0.0)),
        "max_disp_m": step_max(job.current, proposed),
    }
    label = live.spec.get("label") if isinstance(live.spec, dict) else None
    if isinstance(label, str) and label:
        entry["label"] = label
    if warning is not None:
        entry["warnings"] = [warning]
    from .fit import copy_goal_fields

    if not copy_goal_fields(entry, info) and info is not None:
        entry["asymmetry"] = refresh_after(info, proposed)
    job.per_op.append(entry)
    job.current = proposed


def _start_op(job: _Job) -> str:
    index = job.index
    spec = job.ops[index]
    path = f"ops[{index}]"
    name = spec.get("op") if isinstance(spec, dict) else None
    op_started = time.perf_counter()
    try:
        weights = _weights(
            spec if isinstance(spec, dict) else {},
            job.mesh,
            job.obj,
            job.keep_out,
            path,
            job.mirrored,
        )
    except InputError as exc:
        return _skip(job, exc, index, name, op_started)
    use_accel = bool(job.hardware) and isinstance(spec, dict) and spec.get("op") in accel.ACCEL_OPS
    if use_accel:
        try:
            pending = accel.submit_op(
                job.pool, job.hardware, spec, job.current, job.mesh, weights, path, job.obj
            )
        except InputError as exc:
            job.failed = exc.as_dict()
            return "stop"
        job.pending = _Live(pending, spec, weights, index, op_started, path)
        job.index = index + 1
        return "pending"
    try:
        proposed, warning, info = apply_op(spec, job.current, job.mesh, weights, path, job.obj)
    except InputError as exc:
        return _skip(job, exc, index, name, op_started)
    _accept(job, proposed, warning, info, _Live(None, spec, weights, index, op_started, path))
    job.index = index + 1
    return "continue"


def _consume(job: _Job, report: dict) -> None:
    live = job.pending
    pending = live.pending
    try:
        if report.get("state") != "completed":
            accel.fail_provider(report, live.path)
        updated = accel.positions_of(report, job.mesh.vertex_count)
        waited = accel.queued_ms(report)
        warning, info = accel.helper_goal(report)
        if warning is None:
            warning = pending.warning
    except InputError as exc:
        job.failed = exc.as_dict()
        return
    finally:
        accel.release_op(pending)
        job.pending = None
    job.queued_ms += waited
    job.accel_ran = True
    if isinstance(live.spec, dict) and live.spec.get("op") == "fit_silhouette":
        # Score on result, after the base-hash check. status must not write.
        job.fit_hold = {
            "start": np.array(job.current, dtype=np.float64, copy=True),
            "updated": np.array(updated, dtype=np.float64, copy=True),
            "spec": live.spec,
            "info": info,
            "live": live,
        }
        return
    _accept(job, updated, warning, info, live)


def _score_held_fit(job: _Job) -> None:
    """Re-score a parked fit and accept the gated positions. Writes, then restores."""
    hold = job.fit_hold
    job.fit_hold = None
    from .fit import judge_helper_fit

    try:
        updated, warning, info = judge_helper_fit(
            job.obj,
            hold["start"],
            hold["updated"],
            hold["spec"],
            hold["info"],
            hold["live"].path,
        )
    except InputError as exc:
        job.failed = exc.as_dict()
        return
    _accept(job, updated, warning, info, hold["live"])


def _advance(job: _Job, wait: bool) -> None:
    if job.report is not None:
        return
    if job.cancelled:
        _release_pending(job)
        return
    while job.failed is None and not job.finished:
        if job.fit_hold is not None:
            if not wait:
                return
            _score_held_fit(job)
            if job.failed is not None:
                return
            continue
        if job.pending is not None:
            report = job.pool.status(job.pending.pending.job_id)
            if report.get("state") in ("queued", "running"):
                if not wait:
                    return
                try:
                    report = accel.wait_op(job.pool, job.pending.pending)
                except InputError as exc:
                    accel.release_op(job.pending.pending)
                    job.pending = None
                    job.failed = exc.as_dict()
                    return
            if report.get("state") != "completed":
                try:
                    accel.fail_provider(report, job.pending.path)
                except InputError as exc:
                    job.failed = exc.as_dict()
                accel.release_op(job.pending.pending)
                job.pending = None
                return
            _consume(job, report)
            if job.failed is not None:
                return
            continue
        if job.index >= len(job.ops):
            job.finished = True
            return
        outcome = _start_op(job)
        if outcome == "stop":
            return
        if outcome == "pending" and not wait:
            return


def _device(job: _Job, elapsed_ms: int, queued: int | None = None) -> dict:
    if job.accel_ran or job.pending is not None or job.hardware:
        return {
            "used": job.hardware,
            "name": job.hardware,
            "queued_ms": job.queued_ms if queued is None else queued,
            "elapsed_ms": elapsed_ms,
        }
    return {
        "used": "cpu",
        "name": "cpu",
        "queued_ms": 0,
        "elapsed_ms": elapsed_ms,
        "threads": 1,
    }


def _elapsed(job: _Job) -> int:
    return int(round((time.perf_counter() - job.started) * 1000))


def _started(job: _Job) -> dict:
    state = "queued"
    queued = 0
    lease = None
    if job.pending is not None:
        live = job.pool.status(job.pending.pending.job_id)
        state = live.get("state") or "queued"
        queued = accel.queued_ms(live)
        lease = live.get("lease")
    return {
        "ok": True,
        "job_id": job.job_id,
        "request_id": job.request_id,
        "committed": False,
        "state": state,
        "epoch": 0,
        "lease": lease,
        "device": _device(job, _elapsed(job), queued),
        "determinism": {"seed": job.seed, "base_hash": job.base_hash},
        "warnings": [dict(item) for item in job.warnings],
    }


def _provider_view(job: _Job):
    if job.pending is None:
        return None
    live = job.pool.status(job.pending.pending.job_id)
    if live.get("state") not in ("queued", "running"):
        _advance(job, wait=False)
        if job.pending is None:
            return None
        live = job.pool.status(job.pending.pending.job_id)
    return live


def _status(job: _Job) -> dict:
    if job.report is not None:
        committed = bool(job.report.get("committed"))
        if job.cancelled and not committed:
            state = "cancelled"
        elif job.report.get("ok"):
            state = "completed"
        else:
            state = "failed"
        return {
            "ok": True,
            "job_id": job.job_id,
            "action": "status",
            "state": state,
            "committed": committed,
            "lease": None,
            "queued_ms": job.queued_ms,
            "determinism": {"seed": job.seed, "base_hash": job.base_hash},
        }
    _advance(job, wait=False)
    live = _provider_view(job)
    if job.cancelled:
        state = "cancelled"
    elif job.failed is not None and job.pending is None:
        state = "failed"
    elif job.finished or (
        job.fit_hold is not None and job.pending is None and job.index >= len(job.ops)
    ):
        state = "completed"
    elif isinstance(live, dict):
        state = str(live.get("state") or "running")
    else:
        state = "running"
    queued = job.queued_ms
    lease = None
    if isinstance(live, dict):
        queued = accel.queued_ms(live)
        lease = live.get("lease")
    payload = {
        "ok": job.failed is None,
        "job_id": job.job_id,
        "action": "status",
        "state": state,
        "committed": False,
        "queued_ms": queued,
        "lease": lease,
        "device": _device(job, _elapsed(job), queued),
        "determinism": {"seed": job.seed, "base_hash": job.base_hash},
    }
    if isinstance(live, dict):
        for key in ("stage", "step", "steps"):
            if key in live:
                payload[key] = live[key]
    if job.failed is not None:
        payload["error"] = job.failed.get("error")
    return payload


def _cancel(job: _Job) -> dict:
    if job.report is not None:
        return {
            "ok": True,
            "job_id": job.job_id,
            "action": "cancel",
            "state": "completed" if job.report.get("committed") else "cancelled",
            "committed": bool(job.report.get("committed")),
        }
    if job.pending is not None and job.pending.pending is not None:
        accel.cancel_op(job.pool, job.pending.pending)
        _release_pending(job)
    job.cancelled = True
    return {
        "ok": True,
        "job_id": job.job_id,
        "action": "cancel",
        "state": "cancelled",
        "committed": False,
    }


def _cancelled_report(job: _Job) -> dict:
    return {
        "ok": True,
        "job_id": job.job_id,
        "request_id": job.request_id,
        "committed": False,
        "state": "cancelled",
        "epoch": 0,
        "determinism": {"seed": job.seed, "base_hash": job.base_hash},
        "warnings": [dict(item) for item in job.warnings],
    }


def _finish_guards(job: _Job) -> list:
    tripped = [dict(item) for item in job.tripped]
    if job.limited_total:
        tripped.append({
            "guard": "max_displacement_m",
            "detail": (
                f"{job.limited_total} vertex limits applied at {job.max_m} m "
                "from the start positions."
            ),
            "action": "clamped",
        })
    if job.held is not None and int(np.count_nonzero(job.held)):
        tripped.append({
            "guard": "keep_out",
            "detail": f"{int(np.count_nonzero(job.held))} vertices held at their start positions.",
            "action": "clamped",
        })
    return tripped


def _commit(job: _Job) -> dict:
    ran = any(not item.get("skipped") for item in job.per_op)
    checkpoint_info = None
    committed = False
    if ran and not job.dry_run:
        error = _epoch_error(job)
        if error is not None:
            job.report = error
            return copy.deepcopy(error)
        if _want_checkpoint(job.dry_run, job.checkpoint):
            name = _checkpoint_name(job.checkpoint, job.request_id)
            checkpoint_info = job.worker._create_checkpoint(name)
        original_f32 = _read_f32(job.obj)
        _write_result(
            job.obj,
            original_f32,
            job.original,
            job.current,
            job.layer_name,
            job.editing,
            job.origin_f32,
        )
        committed = True
    elapsed_ms = _elapsed(job)
    if job.accel_ran:
        device = {
            "used": job.hardware,
            "name": job.hardware,
            "queued_ms": job.queued_ms,
            "elapsed_ms": elapsed_ms,
        }
    else:
        device = {
            "used": "cpu",
            "name": "cpu",
            "queued_ms": 0,
            "elapsed_ms": elapsed_ms,
            "threads": 1,
        }
    payload = {
        "ok": True,
        "job_id": job.job_id,
        "request_id": job.request_id,
        "committed": committed,
        "state": "completed",
        "epoch": 0,
        "device": device,
        "determinism": {
            "seed": job.seed,
            "base_hash": job.base_hash,
            "result_hash": _hash_positions(job.current),
        },
        "stats": _stats(job.original, job.current, job.mesh, job.mirrored),
        "per_op": copy.deepcopy(job.per_op),
        "warnings": copy.deepcopy(job.warnings),
        "guards": {"tripped": _finish_guards(job)},
        "checkpoint": checkpoint_info,
    }
    if job.layer_name is not None:
        payload["layer"] = job.layer_name
    job.report = payload
    return copy.deepcopy(payload)


def _epoch_error(job: _Job):
    live = _read_f32(job.obj)
    if accel.base_unchanged(job.start_f32, live):
        return None
    return accel.epoch_mismatch_error(
        job.base_hash,
        _hash_positions(np.ascontiguousarray(live, dtype=np.float64)),
    )


def _result(job: _Job) -> dict:
    if job.report is not None:
        return copy.deepcopy(job.report)
    if job.cancelled:
        _release_pending(job)
        job.report = _cancelled_report(job)
        return copy.deepcopy(job.report)
    # The fit re-score writes the mesh. Refuse a changed base before that write.
    if job.fit_hold is not None and not job.dry_run:
        error = _epoch_error(job)
        if error is not None:
            job.report = error
            return copy.deepcopy(error)
    _advance(job, wait=True)
    if job.cancelled:
        job.report = _cancelled_report(job)
        return copy.deepcopy(job.report)
    if job.failed is not None:
        job.report = job.failed
        return copy.deepcopy(job.failed)
    if not job.finished:
        job.failed = InputError(
            "ACCEL_FAILED",
            "Sculpt job did not finish.",
            "job_id",
            {"job_id": job.job_id},
        ).as_dict()
        job.report = job.failed
        return copy.deepcopy(job.report)
    return _commit(job)


def launch(**fields) -> dict:
    """Submit the helper work and return ``job_id``. Does not write the mesh."""
    if fields.get("start_f32") is None:
        raise InputError("ACCEL_FAILED", "Sculpt job has no base positions.", "device", {})
    record = _Job(**fields)
    _advance(record, wait=False)
    if record.failed is not None and record.pending is None:
        _release_pending(record)
        return record.failed
    _JOBS[record.job_id] = record
    return _started(record)


def job(worker, job_id=None, action=None, **extra):
    """Report, cancel, or commit one sculpt helper job.

    ``worker`` is the scene-thread worker. ``result`` uses it for the checkpoint.
    """
    try:
        if extra:
            unknown = sorted(extra)
            raise InputError(
                "INVALID_PARAM",
                f"Unknown key {unknown[0]!r}. Valid keys: {list(_KEYS)}.",
                unknown[0],
                {"valid_keys": list(_KEYS), "unknown": unknown},
            )
        if not isinstance(action, str) or action not in _ACTIONS:
            raise InputError(
                "INVALID_PARAM",
                "action must be status, cancel, or result.",
                "action",
                {"valid": list(_ACTIONS)},
            )
        if not isinstance(job_id, str) or not job_id:
            raise InputError("INVALID_PARAM", "job_id must be a non-empty string.", "job_id", {})
        record = _JOBS.get(job_id)
        if record is None:
            raise InputError("INVALID_PARAM", f"Unknown job_id {job_id!r}.", "job_id", {})
        if worker is not None:
            record.worker = worker
        if action == "status":
            return _status(record)
        if action == "cancel":
            return _cancel(record)
        return _result(record)
    except InputError as exc:
        return exc.as_dict()
