# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host side of the sculpt accelerator.

``cuda`` and ``mps`` run smooth, detail_smooth, and inflate through
``providers.ProviderPool``. The pool's single GPU lease is taken because the
helper registry sets ``hardware`` to ``cuda`` or ``mps``. The call submits,
waits, and returns. Commit stays on the scene thread and only happens when
the base positions still match.

The helper config file is ``/etc/blinder/sculpt_accel.json``. It names the
helper venv (for example ``/opt/blinder-sculpt-accel``), not the Direct3D
venv. Torch is not imported here.

Spec §24 limits are for a later SteamBox comparison. CI does not download
torch and does not run that comparison.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path

import numpy as np

from .ops import accel_parameters
from .regions import InputError

CONFIG_PATH = "/etc/blinder/sculpt_accel.json"
PROVIDER = "sculpt_accel"
TASK = "sculpt"
DEVICES = ("auto", "cpu", "cuda", "mps")
GPU_DEVICES = ("cuda", "mps")
ACCEL_OPS = ("smooth", "detail_smooth", "inflate")
ARRAYS = ("positions.npy", "offsets.npy", "neighbors.npy", "triangles.npy", "weights.npy")
# Spec §24. SteamBox only.
PARITY_SINGLE_PASS = 1e-6
PARITY_ITERATIVE = 1e-5


class Plan:
    """What ``blinder_sculpt`` should do with ``device``."""

    def __init__(self, hardware: str | None = None, warning: dict | None = None, error: dict | None = None):
        self.hardware = hardware
        self.warning = warning
        self.error = error


def parity_limit(op: str, diagonal_m: float) -> float:
    """Maximum |GPU-CPU| in metres. Not evaluated in CI."""
    if op == "inflate":
        return PARITY_SINGLE_PASS * float(diagonal_m)
    if op in ("smooth", "detail_smooth"):
        return PARITY_ITERATIVE * float(diagonal_m)
    raise ValueError(f"No parity limit for {op!r}")


def dependency_missing(device: str) -> dict:
    return {
        "ok": False,
        "error": {
            "code": "DEPENDENCY_MISSING",
            "message": (
                f"device {device} needs the sculpt_accel helper. "
                f"It is not configured. Add {CONFIG_PATH} pointing at the helper venv "
                "(for example /opt/blinder-sculpt-accel) and register that provider. "
                "The mesh was not moved."
            ),
            "path": "device",
            "details": {"device": device, "config": CONFIG_PATH, "valid": list(GPU_DEVICES)},
        },
    }


def _invalid_device(device) -> dict:
    return {
        "ok": False,
        "error": {
            "code": "INVALID_PARAM",
            "message": "device must be auto, cpu, cuda, or mps.",
            "path": "device",
            "details": {"valid": list(DEVICES), "got": device if isinstance(device, str) else type(device).__name__},
        },
    }


def _fallback_warning() -> dict:
    return {
        "code": "DEVICE_FALLBACK",
        "message": (
            "device auto found no sculpt accelerator. Used the cpu path. "
            f"Configure {CONFIG_PATH} and register sculpt_accel to use cuda or mps."
        ),
        "path": "device",
    }


def accelerator_hardware(pool) -> str | None:
    """``cuda`` or ``mps`` when the pool has a sculpt_accel provider, else None."""
    if pool is None or not hasattr(pool, "catalog"):
        return None
    catalog = pool.catalog()
    providers = catalog.get("providers") if isinstance(catalog, dict) else None
    if not isinstance(providers, dict):
        return None
    spec = providers.get(PROVIDER)
    if not isinstance(spec, dict):
        return None
    hardware = spec.get("hardware")
    tasks = spec.get("tasks") or []
    if hardware not in GPU_DEVICES:
        return None
    if TASK not in tasks:
        return None
    return hardware


def plan_device(device, pool) -> Plan:
    """Choose the numpy path, the helper, or an error. Does not touch the mesh."""
    if not isinstance(device, str) or device not in DEVICES:
        return Plan(error=_invalid_device(device))
    if device == "cpu":
        return Plan()
    found = accelerator_hardware(pool)
    if device == "auto":
        if found is None:
            return Plan(warning=_fallback_warning())
        return Plan(hardware=found)
    if found != device:
        return Plan(error=dependency_missing(device))
    return Plan(hardware=found)


def base_unchanged(start_f32: np.ndarray, live_f32: np.ndarray) -> bool:
    return np.array_equal(np.ascontiguousarray(start_f32), np.ascontiguousarray(live_f32))


def base_changed_error(base_hash: str, mesh_hash: str) -> dict:
    return {
        "ok": False,
        "error": {
            "code": "BASE_CHANGED",
            "message": (
                f"Base mesh changed while the accelerator ran (base_hash {base_hash}). "
                "The result was not committed."
            ),
            "path": "object",
            "details": {"base_hash": base_hash, "mesh_hash": mesh_hash},
        },
    }


def epoch_mismatch_error(base_hash: str, mesh_hash: str) -> dict:
    """Stale base on the job path. The synchronous path stays ``BASE_CHANGED``."""
    return {
        "ok": False,
        "error": {
            "code": "EPOCH_MISMATCH",
            "message": (
                f"Base mesh changed while the accelerator ran (base_hash {base_hash}). "
                "The result was not committed."
            ),
            "path": "object",
            "details": {"base_hash": base_hash, "mesh_hash": mesh_hash},
        },
    }


def _fail(code: str, message: str, path: str, details: dict | None = None) -> None:
    raise InputError(code, message, path, details or {})


def _provider_failure(report: dict, path: str) -> None:
    message = str(report.get("error") or "Sculpt accelerator failed.")
    marker = "INVALID_PARAM:"
    if marker in message:
        text = message.split(marker, 1)[1].strip() or message
        _fail("INVALID_PARAM", text, f"{path}.volume_pct", {"state": report.get("state")})
    lowered = message.lower()
    if (
        "not configured" in lowered
        or "torch is not installed" in lowered
        or "BLINDER_SCULPT_ACCEL_PYTHON" in message
    ):
        _fail(
            "DEPENDENCY_MISSING",
            message,
            "device",
            {"config": CONFIG_PATH, "state": report.get("state")},
        )
    _fail("ACCEL_FAILED", message, path, {"state": report.get("state")})


def _wait(pool, job_id: str, timeout_s: float) -> dict:
    deadline = time.monotonic() + timeout_s
    while True:
        report = pool.status(job_id)
        if report.get("state") not in ("queued", "running"):
            return report
        if time.monotonic() >= deadline:
            try:
                pool.cancel(job_id)
            except Exception:
                pass
            _fail("ACCEL_FAILED", "Sculpt accelerator timed out.", "device", {"job_id": job_id})
        time.sleep(0.02)


def _write_arrays(directory: Path, positions: np.ndarray, mesh, weights: np.ndarray) -> list[str]:
    arrays = {
        "positions.npy": np.ascontiguousarray(positions, dtype=np.float64),
        "offsets.npy": np.ascontiguousarray(mesh.offsets, dtype=np.int32),
        "neighbors.npy": np.ascontiguousarray(mesh.neighbors, dtype=np.int32),
        "triangles.npy": np.ascontiguousarray(mesh.triangles, dtype=np.int32),
        "weights.npy": np.ascontiguousarray(weights, dtype=np.float64),
    }
    paths = []
    for name, array in arrays.items():
        path = directory / name
        np.save(path, array)
        paths.append(str(path))
    return paths


def _read_positions(report: dict, count: int) -> np.ndarray:
    result = report.get("result")
    artifacts = result.get("artifacts") if isinstance(result, dict) else None
    if not isinstance(artifacts, list):
        _fail("ACCEL_FAILED", "Sculpt accelerator returned no artifacts.", "device", {})
    path = None
    for item in artifacts:
        if isinstance(item, dict) and item.get("type") == "mesh":
            path = item.get("absolute_path")
            break
    if not isinstance(path, str) or not path:
        _fail("ACCEL_FAILED", "Sculpt accelerator returned no mesh artifact.", "device", {})
    loaded = np.load(path)
    out = np.ascontiguousarray(loaded, dtype=np.float64)
    if out.shape != (count, 3) or not np.isfinite(out).all():
        _fail(
            "ACCEL_FAILED",
            "Sculpt accelerator returned positions that do not match the mesh.",
            "device",
            {"shape": list(out.shape), "vertices": count},
        )
    return out


class Pending:
    """One helper submission. The array directory stays until the provider is done."""

    def __init__(self, job_id: str, directory: Path, warning, timeout_s: float, path: str):
        self.job_id = job_id
        self.directory = directory
        self.warning = warning
        self.timeout_s = timeout_s
        self.path = path


def _timeout_s(pool) -> float:
    catalog = pool.catalog()
    providers = catalog.get("providers") if isinstance(catalog, dict) else None
    if isinstance(providers, dict) and isinstance(providers.get(PROVIDER), dict):
        return float(providers[PROVIDER].get("timeout_s", 600.0))
    return 600.0


def queued_ms(report: dict) -> int:
    queued = report.get("queued_ms", 0)
    if isinstance(queued, bool) or not isinstance(queued, int):
        return 0
    return queued


def fail_provider(report: dict, path: str) -> None:
    """Raise ``InputError`` for a provider report that is not a completed mesh."""
    _provider_failure(report, path)


def positions_of(report: dict, count: int) -> np.ndarray:
    return _read_positions(report, count)


def release_op(pending: Pending) -> None:
    directory = pending.directory
    pending.directory = None
    if directory is not None:
        shutil.rmtree(directory, ignore_errors=True)


def submit_op(pool, hardware: str, spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str) -> Pending:
    """Submit one helper op and return. Does not wait and does not write the scene mesh.

    The caller keeps ``pending`` until :func:`release_op`. Deleting the arrays
    while the helper is still reading them fails the provider job.
    """
    params, warning = accel_parameters(spec, mesh, path)
    params["device"] = hardware
    if params["op"] == "inflate" and "volume_pct" in params:
        params["diagonal_m"] = float(mesh.diagonal_m)
    timeout_s = _timeout_s(pool)
    directory = Path(tempfile.mkdtemp(prefix="blinder-sculpt-accel-"))
    try:
        inputs = _write_arrays(directory, positions, mesh, weights)
        submitted = pool.submit(PROVIDER, TASK, parameters=params, inputs=inputs)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    job_id = submitted.get("job_id")
    if not isinstance(job_id, str) or not job_id:
        shutil.rmtree(directory, ignore_errors=True)
        _fail("ACCEL_FAILED", "Sculpt accelerator did not return a job id.", path, {})
    return Pending(job_id, directory, warning, timeout_s, path)


def wait_op(pool, pending: Pending) -> dict:
    """Block until the provider leaves ``queued`` / ``running``."""
    return _wait(pool, pending.job_id, pending.timeout_s)


def cancel_op(pool, pending: Pending) -> dict:
    """Cancel the provider job and drop the arrays once it is no longer running."""
    report = pool.cancel(pending.job_id)
    deadline = time.monotonic() + 5.0
    while report.get("state") in ("queued", "running") and time.monotonic() < deadline:
        time.sleep(0.02)
        report = pool.status(pending.job_id)
    if report.get("state") not in ("queued", "running"):
        release_op(pending)
    return report


def apply(pool, hardware: str, spec: dict, positions: np.ndarray, mesh, weights: np.ndarray, path: str):
    """Run one accel op. Returns ``(positions, warning, info, queued_ms)``.

    Uses ``pool.submit`` / ``pool.status``. Does not write the scene mesh.
    ``submit_op`` is the same submission without the wait, for ``blinder_sculpt_job``.
    """
    params, warning = accel_parameters(spec, mesh, path)
    params["device"] = hardware
    if params["op"] == "inflate" and "volume_pct" in params:
        params["diagonal_m"] = float(mesh.diagonal_m)
    catalog = pool.catalog()
    spec_timeout = 600.0
    providers = catalog.get("providers") if isinstance(catalog, dict) else None
    if isinstance(providers, dict) and isinstance(providers.get(PROVIDER), dict):
        spec_timeout = float(providers[PROVIDER].get("timeout_s", 600.0))
    directory = Path(tempfile.mkdtemp(prefix="blinder-sculpt-accel-"))
    try:
        inputs = _write_arrays(directory, positions, mesh, weights)
        submitted = pool.submit(PROVIDER, TASK, parameters=params, inputs=inputs)
        job_id = submitted.get("job_id")
        if not isinstance(job_id, str) or not job_id:
            _fail("ACCEL_FAILED", "Sculpt accelerator did not return a job id.", path, {})
        report = _wait(pool, job_id, spec_timeout)
        if report.get("state") != "completed":
            _provider_failure(report, path)
        updated = _read_positions(report, int(positions.shape[0]))
        queued = report.get("queued_ms", 0)
        if isinstance(queued, bool) or not isinstance(queued, int):
            queued = 0
        return updated, warning, None, queued
    finally:
        shutil.rmtree(directory, ignore_errors=True)
