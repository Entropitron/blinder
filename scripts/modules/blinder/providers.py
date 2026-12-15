# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Local producer protocol. Only the host supplies commands, never an MCP request.

A provider is a trusted executable, not a sandbox. It reads request.json in a
private working directory and writes result.json plus relative artifact files.
An executable may be a client for a remote model. Blinder needs no model SDK.

The host hashes the executable and every absolute file path in the command.
A content change invalidates reuse even when the version string is unchanged.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
import uuid

from .export import _sha256_file
from .scene_ir_schema import validate_instance


def _encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def _output(root, name):
    if not isinstance(name, str) or not name or Path(name).is_absolute() or ".." in Path(name).parts:
        raise ValueError(f"Expected relative artifact path, got {name!r}")
    path = root / name
    reserved = {"request.json", "result.json", ".digest", "provenance.json"}
    if not path.is_file() or path.resolve() != path or path.name in reserved:
        raise ValueError(f"Invalid output artifact: {name!r}")
    return path


def _command_provenance(command):
    """Identity of the executable and absolute scripts, independent of cache location."""
    if not isinstance(command, list) or not command:
        raise ValueError("Provider command must be a nonempty list")
    entries = []
    for index, part in enumerate(command):
        if not isinstance(part, str) or not part:
            raise ValueError("Provider command entries must be nonempty strings")
        path = Path(part)
        if index != 0 and not (path.is_absolute() and path.is_file()):
            continue
        if not path.is_file():
            raise ValueError(f"Provider executable is not a file: {part}")
        entries.append({"index": index, "sha256": _sha256_file(path)})
    return entries


def _read_provenance(root):
    path = root / "provenance.json"
    if not path.is_file() or path.is_symlink():
        raise ValueError("Corrupt provider cache entry; remove it before retrying")
    try:
        recorded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Corrupt provider cache entry; remove it before retrying") from exc
    command = recorded.get("command") if isinstance(recorded, dict) else None
    valid = (
        isinstance(recorded, dict)
        and recorded.get("version") == 1
        and isinstance(command, list)
        and all(
            isinstance(item, dict)
            and isinstance(item.get("index"), int)
            and not isinstance(item.get("index"), bool)
            and isinstance(item.get("sha256"), str)
            for item in command
        )
    )
    if not valid:
        raise ValueError("Corrupt provider cache entry; remove it before retrying")
    return recorded


_STDERR_TAIL_BYTES = 4096
_SSL_FILE_ENV = ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE")


def _provider_env():
    """Drop CA env vars that point at missing files so HTTPS downloads still work."""
    env = os.environ.copy()
    for key in _SSL_FILE_ENV:
        path = env.get(key)
        if path and not Path(path).is_file():
            del env[key]
    path = env.get("SSL_CERT_DIR")
    if path and not Path(path).is_dir():
        del env["SSL_CERT_DIR"]
    return env


def _read_provider_error(root):
    """Optional ``{"error": "..."}`` written by a provider before a nonzero exit."""
    path = root / "error.json"
    if not path.is_file() or path.is_symlink():
        return ""
    try:
        payload = json.loads(path.read_bytes()[:8192].decode("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return ""
    if not isinstance(payload, dict):
        return ""
    message = payload.get("error")
    if not isinstance(message, str):
        return ""
    text = " ".join(message.split())
    if len(text) > _STDERR_TAIL_BYTES:
        text = text[:_STDERR_TAIL_BYTES]
    return text


def _stderr_text(tail):
    if not tail:
        return ""
    text = " ".join(bytes(tail).decode("utf-8", errors="replace").split())
    if len(text) > _STDERR_TAIL_BYTES:
        text = text[-_STDERR_TAIL_BYTES:]
    return text


def _provider_error(root, returncode, tail):
    detail = _read_provider_error(root) or _stderr_text(tail)
    base = f"Provider exited with status {returncode}"
    if not detail:
        return base
    return f"{base}: {detail}"


def _consume_stderr(pipe, bucket):
    try:
        while True:
            chunk = pipe.read(1024)
            if not chunk:
                break
            bucket.extend(chunk)
            if len(bucket) > _STDERR_TAIL_BYTES:
                del bucket[:-_STDERR_TAIL_BYTES]
    except Exception:
        return


def _with_absolute_paths(directory, result):
    """Copy a completed result and add an absolute path for each artifact.

    The stored result.json keeps protocol-relative paths. The cache directory
    is only known after the job directory is renamed into place, so the
    absolute path is attached when status is reported.
    """
    reported = copy.deepcopy(result)
    root = Path(directory)
    artifacts = reported.get("artifacts")
    if not isinstance(artifacts, list):
        return reported
    for item in artifacts:
        if not isinstance(item, dict):
            continue
        rel = item.get("path")
        if isinstance(rel, str) and rel and not Path(rel).is_absolute():
            item["absolute_path"] = str(root / rel)
    return reported


def _read_result(root, provider):
    result = json.loads((root / "result.json").read_text(encoding="utf-8"))
    if not isinstance(result, dict) or result.get("version") != 1:
        raise ValueError("Expected provider result version 1")
    artifacts = result.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        raise ValueError("Expected at least one output artifact")
    seen = set()
    for item in artifacts:
        if not isinstance(item, dict) or item.get("type") not in provider["outputs"]:
            raise ValueError("Undeclared artifact type")
        path = _output(root, item.get("path"))
        if path in seen:
            raise ValueError(f"Repeated artifact {item['path']!r}")
        seen.add(path)
        item["sha256"] = _sha256_file(path)
        item["bytes"] = path.stat().st_size
    _encode(result)
    return result


def _read_progress(path: Path) -> dict:
    """Read one progress snapshot. Extra keys are ignored. A bad file raises."""
    payload = json.loads(path.read_text(encoding="utf-8")[:4096])
    if not isinstance(payload, dict):
        raise TypeError("progress payload")
    fraction = payload.get("fraction")
    if type(fraction) not in (int, float) or not 0 <= float(fraction) <= 1:
        raise ValueError("progress fraction")
    snap = {"fraction": float(fraction)}
    stage = payload.get("stage")
    if isinstance(stage, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", stage):
        snap["stage"] = stage
    for key in ("step", "steps"):
        value = payload.get(key)
        if type(value) is int and 0 <= value <= 1_000_000:
            snap[key] = value
    return snap


class ProviderPool:
    """One pool per server; a job never owns or mutates the live scene."""

    def __init__(self):
        self._providers = {}
        self._jobs = {}
        self._progress = {}
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="blinder-provider")
        config = os.environ.get("BLINDER_PROVIDERS")
        if not config:
            return
        registry = json.loads(Path(config).read_text(encoding="utf-8"))
        if registry.get("version") != 1:
            raise ValueError("Expected BLINDER_PROVIDERS registry version 1")
        self._root = Path(registry["cache_dir"]).resolve()
        for name, spec in registry["providers"].items():
            for field in ("command", "tasks", "outputs"):
                items = spec.get(field)
                if not isinstance(items, list) or not items or not all(isinstance(s, str) and s for s in items):
                    raise ValueError(f"{name}: {field} must be a nonempty list of strings")
            if not Path(spec["command"][0]).is_absolute() or not spec.get("version"):
                raise ValueError(f"{name}: provide an absolute executable path and a provider version")
            if not isinstance(spec.get("deterministic", False), bool):
                raise ValueError(f"{name}: deterministic must be a boolean")
            if not 0 < float(spec.get("timeout_s", 600)) <= 86400:
                raise ValueError(f"{name}: timeout_s must be positive and at most 86400")
            self._providers[name] = spec

    def catalog(self):
        return {"providers": {
            name: {key: spec[key] for key in ("version", "tasks", "outputs", "parameters", "deterministic",
                                             "hardware", "cost", "timeout_s")
                   if key in spec}
            for name, spec in self._providers.items()
        }}

    def submit(self, provider, task, *, parameters=None, inputs=None):
        spec = self._providers.get(provider)
        if not spec or task not in spec["tasks"]:
            raise ValueError("Unknown provider or task; inspect the provider catalog")
        parameters = parameters or {}
        validate_instance(parameters, spec.get("parameters", {"type": "object"}))
        files = []
        for value in inputs or []:
            path = Path(value).resolve(strict=True)
            if not path.is_file():
                raise ValueError(f"Input is not a file: {value!r}")
            files.append({"path": str(path), "sha256": _sha256_file(path)})
        request = {"version": 1, "provider": provider, "provider_version": spec["version"],
                   "task": task, "parameters": parameters, "inputs": files}
        provenance = _command_provenance(spec["command"])
        key = hashlib.sha256(_encode([provider, spec, request, provenance])).hexdigest()
        if not spec.get("deterministic", False):
            key = uuid.uuid4().hex
        if key in self._jobs and not self._jobs[key][0].done():
            return self.status(key)
        # Bound retained job handles, independently of the on-disk artifact cache.
        if len(self._jobs) >= 128:
            finished = next((k for k, (future, _) in self._jobs.items() if future.done()), None)
            if finished is None:
                raise ValueError("Provider queue is full")
            del self._jobs[finished]
            self._progress.pop(finished, None)
        self._progress.pop(key, None)
        cancel = threading.Event()
        future = self._executor.submit(self._run, spec, request, key, cancel, provenance)
        self._jobs[key] = (future, cancel)
        return self.status(key)

    def _restore(self, key):
        if not self._providers or not re.fullmatch(r"(?:[0-9a-f]{32}|[0-9a-f]{64})", key):
            raise ValueError("Unknown provider job")
        final = self._root / key
        if not final.is_dir() or final.is_symlink():
            raise ValueError("Unknown provider job")
        request = json.loads((final / "request.json").read_text(encoding="utf-8"))
        spec = self._providers.get(request["provider"])
        if not spec or spec["version"] != request["provider_version"]:
            raise ValueError("Provider not installed at the recorded version")
        recorded = _read_provenance(final)
        if recorded["command"] != _command_provenance(spec["command"]):
            raise ValueError("Provider executable or script changed; cached job is stale")
        cached = _read_result(final, spec)
        digest = hashlib.sha256(_encode([request, cached, recorded])).hexdigest()
        if digest != (final / ".digest").read_text(encoding="utf-8"):
            raise ValueError("Corrupt provider cache entry; remove it before retrying")
        return {"directory": str(final), "cached": True, "result": cached, "provenance": recorded["command"]}

    def _run(self, spec, request, key, cancel, provenance):
        self._root.mkdir(parents=True, exist_ok=True)
        final = self._root / key
        if final.exists():
            return self._restore(key)

        with tempfile.TemporaryDirectory(dir=self._root) as tmp:
            root = Path(tmp)
            (root / "request.json").write_bytes(_encode(request))
            deadline = time.monotonic() + float(spec.get("timeout_s", 600))
            stderr_tail = bytearray()
            with subprocess.Popen(spec["command"], cwd=root, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                  env=_provider_env()) as process:
                reader = threading.Thread(
                    target=_consume_stderr, args=(process.stderr, stderr_tail), daemon=True)
                reader.start()
                returncode = 0
                try:
                    while process.poll() is None:
                        # Optional progress snapshots are advisory; a partial write
                        # must not turn a successful build into a failed job.
                        try:
                            self._progress[key] = _read_progress(root / "progress.json")
                        except (OSError, UnicodeError, ValueError, KeyError, TypeError):
                            pass
                        if cancel.wait(.05) or time.monotonic() >= deadline:
                            process.kill()
                            if cancel.is_set():
                                return None
                            raise TimeoutError("Provider execution timed out")
                    returncode = process.returncode
                finally:
                    if process.poll() is None:
                        process.kill()
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            pass
                    reader.join(timeout=2)
            if returncode != 0:
                raise RuntimeError(_provider_error(root, returncode, stderr_tail))
            result = _read_result(root, spec)
            for item in request["inputs"]:
                if _sha256_file(item["path"]) != item["sha256"]:
                    raise ValueError("Input changed while provider was running")
            if _command_provenance(spec["command"]) != provenance:
                raise ValueError("Provider executable or script changed while the job was running")
            if cancel.is_set():
                return None
            recorded = {"version": 1, "command": provenance}
            (root / "result.json").write_bytes(_encode(result))
            (root / "provenance.json").write_bytes(_encode(recorded))
            (root / ".digest").write_text(
                hashlib.sha256(_encode([request, result, recorded])).hexdigest(), encoding="utf-8")
            result_report = {"directory": str(final), "cached": False, "result": result,
                             "provenance": provenance}
            try:
                root.rename(final)
            except OSError:
                # A different server may have finished the same deterministic task.
                if not final.is_dir() or self._restore(key)["result"] != result:
                    raise
                return self._restore(key)
            return result_report

    def status(self, job_id):
        if job_id not in self._jobs:
            restored = self._restore(job_id)
            restored["result"] = _with_absolute_paths(restored["directory"], restored["result"])
            return {"job_id": job_id, "state": "completed", **restored}
        future, _ = self._jobs[job_id]
        report = {"job_id": job_id}
        if not future.done():
            report["state"] = "running" if future.running() else "queued"
            snap = self._progress.get(job_id)
            if isinstance(snap, dict):
                report.update(snap)
        elif future.cancelled():
            report["state"] = "cancelled"
        elif future.exception():
            report.update(state="failed", error=str(future.exception()))
        elif future.result() is None:
            report["state"] = "cancelled"
        else:
            payload = dict(future.result())
            payload["result"] = _with_absolute_paths(payload["directory"], payload["result"])
            report.update(state="completed", **payload)
        return report

    def cancel(self, job_id):
        future, event = self._jobs[job_id]
        event.set()
        future.cancel()
        return self.status(job_id)

    def close(self):
        for key in self._jobs:
            self.cancel(key)
        self._executor.shutdown(wait=True, cancel_futures=True)
