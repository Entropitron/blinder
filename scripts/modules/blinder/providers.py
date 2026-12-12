# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Local producer protocol. Only the host supplies commands, never an MCP request.

A provider is a trusted executable, not a sandbox. It reads request.json in a
private working directory and writes result.json plus relative artifact files.
An executable may be a client for a remote model. Blinder needs no model SDK.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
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
    if not path.is_file() or path.resolve() != path or path.name in {"request.json", "result.json", ".digest"}:
        raise ValueError(f"Invalid output artifact: {name!r}")
    return path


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
        key = hashlib.sha256(_encode([provider, spec, request])).hexdigest()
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
        future = self._executor.submit(self._run, spec, request, key, cancel)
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
        cached = _read_result(final, spec)
        if hashlib.sha256(_encode([request, cached])).hexdigest() != (final / ".digest").read_text():
            raise ValueError("Corrupt provider cache entry; remove it before retrying")
        return {"directory": str(final), "cached": True, "result": cached}

    def _run(self, spec, request, key, cancel):
        self._root.mkdir(parents=True, exist_ok=True)
        final = self._root / key
        if final.exists():
            return self._restore(key)

        with tempfile.TemporaryDirectory(dir=self._root) as tmp:
            root = Path(tmp)
            (root / "request.json").write_bytes(_encode(request))
            deadline = time.monotonic() + float(spec.get("timeout_s", 600))
            with subprocess.Popen(spec["command"], cwd=root, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
                while process.poll() is None:
                    # Optional progress snapshots are advisory; a partial write
                    # must not turn a successful build into a failed job.
                    try:
                        with (root / "progress.json").open(encoding="utf-8") as stream:
                            fraction = json.loads(stream.read(1024))["fraction"]
                        if type(fraction) in (int, float) and 0 <= fraction <= 1:
                            self._progress[key] = fraction
                    except (OSError, ValueError, KeyError, TypeError):
                        pass
                    if cancel.wait(.05) or time.monotonic() >= deadline:
                        process.kill()
                        if cancel.is_set():
                            return None
                        raise TimeoutError("Provider execution timed out")
                if process.returncode != 0:
                    raise RuntimeError(f"Provider exited with status {process.returncode}")
            result = _read_result(root, spec)
            for item in request["inputs"]:
                if _sha256_file(item["path"]) != item["sha256"]:
                    raise ValueError("Input changed while provider was running")
            if cancel.is_set():
                return None
            (root / "result.json").write_bytes(_encode(result))
            (root / ".digest").write_text(hashlib.sha256(_encode([request, result])).hexdigest())
            try:
                root.rename(final)
            except OSError:
                # A different server may have finished the same deterministic task.
                if not final.is_dir() or self._restore(key)["result"] != result:
                    raise
                return self._restore(key)
            return {"directory": str(final), "cached": False, "result": result}

    def status(self, job_id):
        if job_id not in self._jobs:
            return {"job_id": job_id, "state": "completed", **self._restore(job_id)}
        future, _ = self._jobs[job_id]
        report = {"job_id": job_id}
        if not future.done():
            report["state"] = "running" if future.running() else "queued"
            if job_id in self._progress:
                report["fraction"] = self._progress[job_id]
        elif future.cancelled():
            report["state"] = "cancelled"
        elif future.exception():
            report.update(state="failed", error=str(future.exception()))
        elif future.result() is None:
            report["state"] = "cancelled"
        else:
            report.update(state="completed", **future.result())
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
