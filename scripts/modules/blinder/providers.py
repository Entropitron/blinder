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
from contextlib import contextmanager
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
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


# Direct3D records the device string (default "cuda"), so these share one lease.
# Any other hardware value, including a missing field, stays on the CPU workers.
_GPU_HARDWARE = frozenset({"gpu", "cuda", "mps"})
_MAX_JOBS = 128
_CACHE_KEY = re.compile(r"(?:[0-9a-f]{32}|[0-9a-f]{64})")
_ADAPTER_SKIP = frozenset({
    "brush_torch.py",
    "closest_torch.py",
    "detail_torch.py",
    "fit_silhouette_diff.py",
    "shape_torch.py",
    "stroke_torch.py",
})
_DISCOVERY_TIMEOUT_S = 15
# Process-wide GPU lease. ProviderPool GPU jobs and in-process GPU callers
# (local image generation) take this same lock so they cannot occupy VRAM together.
_PROCESS_GPU_LOCK = threading.Lock()
_DISCOVERED_ADAPTERS: dict[str, Path] = {}


@contextmanager
def gpu_lease():
    """Hold the process-wide GPU lease shared with ``ProviderPool`` GPU jobs.

    Local GPU work such as image generation uses this so it serializes with
    provider jobs whose ``hardware`` is ``gpu``, ``cuda``, or ``mps``.
    """
    _PROCESS_GPU_LOCK.acquire()
    try:
        yield
    finally:
        _PROCESS_GPU_LOCK.release()


def _host_python() -> str:
    """Python that can run adapter ``--print-registry`` without starting Blinder."""
    name = Path(sys.executable).name.lower()
    if name.startswith("python"):
        return sys.executable
    here = Path(__file__).resolve()
    roots = [here.parents[3], here.parents[2], Path(sys.executable).resolve().parent]
    relatives = (
        Path("python") / "bin" / "python3.13",
        Path("python") / "bin" / "python3",
        Path("resources") / "python" / "bin" / "python3.13",
        Path("resources") / "python" / "bin" / "python3",
    )
    for root in roots:
        for relative in relatives:
            candidate = root / relative
            if candidate.is_file():
                return str(candidate)
    found = shutil.which("python3") or shutil.which("python")
    return found or sys.executable


def _adapter_directories() -> list[Path]:
    """Checkout kit, installed ``blinder_agent_kit``, and packaged ``agent-kit``."""
    here = Path(__file__).resolve()
    candidates = [
        here.parents[2] / "blinder_agent_kit" / "providers",
        here.parents[3] / "agent-kit" / "providers",
        here.parents[3] / "scripts" / "blinder_agent_kit" / "providers",
        Path(sys.executable).resolve().parent / "agent-kit" / "providers",
    ]
    found: list[Path] = []
    seen: set[Path] = set()
    for path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in seen or not resolved.is_dir():
            continue
        seen.add(resolved)
        found.append(resolved)
    return found


def _adapter_files() -> list[Path]:
    files: list[Path] = []
    seen: set[Path] = set()
    for directory in _adapter_directories():
        for path in sorted(directory.glob("*.py")):
            if path.name in _ADAPTER_SKIP or path.name.startswith("_"):
                continue
            resolved = path.resolve()
            if resolved in seen or not resolved.is_file():
                continue
            seen.add(resolved)
            files.append(resolved)
    return files


def _adapter_prints_registry(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    return "--print-registry" in text


def _validate_provider_spec(name: str, spec: dict) -> None:
    if not isinstance(spec, dict):
        raise ValueError(f"{name}: provider spec must be an object")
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
    hardware = spec.get("hardware")
    if hardware is not None and (
        not isinstance(hardware, str) or not hardware or len(hardware) > 64
    ):
        raise ValueError(f"{name}: hardware must be a nonempty string")


def _print_registry(path: Path) -> dict | None:
    """Ask one adapter for its registry document. Does not import GPU modules here."""
    try:
        completed = subprocess.run(
            [_host_python(), str(path), "--print-registry"],
            check=False,
            capture_output=True,
            timeout=_DISCOVERY_TIMEOUT_S,
            env=_provider_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0 or not completed.stdout:
        return None
    try:
        document = json.loads(completed.stdout.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(document, dict) or document.get("version") != 1:
        return None
    providers = document.get("providers")
    if not isinstance(providers, dict) or not providers:
        return None
    return document


def discover_provider_adapters() -> dict[str, dict]:
    """Load adapter registry snippets. Heavy GPU deps stay out of this process."""
    discovered: dict[str, dict] = {}
    _DISCOVERED_ADAPTERS.clear()
    for path in _adapter_files():
        if not _adapter_prints_registry(path):
            continue
        document = _print_registry(path)
        if document is None:
            continue
        for name, spec in document["providers"].items():
            if not isinstance(name, str) or not name:
                continue
            try:
                _validate_provider_spec(name, spec)
            except (TypeError, ValueError):
                continue
            discovered[name] = spec
            _DISCOVERED_ADAPTERS[name] = path
    return discovered


def _default_cache_dir() -> Path:
    raw = os.environ.get("BLINDER_PROVIDER_CACHE", "").strip()
    if raw:
        return Path(raw).resolve()
    return (Path(tempfile.gettempdir()) / "blinder-provider-cache").resolve()


def _cache_required_files(root: Path) -> bool:
    return all((root / name).is_file() and not (root / name).is_symlink() for name in (
        "request.json", "result.json", "provenance.json", ".digest",
    ))


def _load_adapter_module(path: Path):
    spec = importlib.util.spec_from_file_location(f"blinder_adapter_{path.stem}", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _adapter_settings(module) -> dict:
    settings_from = getattr(module, "settings_from", None)
    if callable(settings_from):
        try:
            settings = settings_from()
        except TypeError:
            try:
                settings = settings_from(None)
            except (Exception, SystemExit):
                settings = {}
        except (Exception, SystemExit):
            settings = {}
        if isinstance(settings, dict):
            return settings
    load_config = getattr(module, "load_config", None)
    if callable(load_config):
        try:
            settings = load_config(None)
        except (Exception, SystemExit):
            settings = {}
        if isinstance(settings, dict):
            return settings
    return {}


def _adapter_install_error(module, settings: dict) -> str | None:
    install_error = getattr(module, "install_error", None)
    if not callable(install_error):
        return None
    try:
        problem = install_error(settings)
    except TypeError:
        try:
            problem = install_error(settings, getattr(module, "PROVIDER", "skintokens"))
        except (Exception, SystemExit) as exc:
            return str(exc)
    except (Exception, SystemExit) as exc:
        return str(exc)
    if problem is None:
        return None
    return str(problem)


def _settings_stub(settings: dict) -> bool:
    stub = settings.get("stub")
    if isinstance(stub, bool):
        return stub
    if isinstance(stub, str) and stub.strip():
        return stub.strip().lower() in {"1", "true", "yes", "on"}
    return False


def _missing_paths(settings: dict) -> list[str]:
    missing: list[str] = []
    for key, value in settings.items():
        if not isinstance(value, str) or not value.strip():
            continue
        if key in {"url", "command", "device", "model", "stub"}:
            continue
        path = Path(value)
        looks_like_path = path.is_absolute() or "/" in value or value.endswith((".py", ".json", ".npz", ".pt", ".pth", ".ckpt"))
        if looks_like_path and not path.exists():
            missing.append(f"{key}={value}")
    return missing


def _adapter_path_for(name: str, spec: dict | None) -> str | None:
    recorded = _DISCOVERED_ADAPTERS.get(name)
    if recorded is not None:
        return str(recorded)
    if not spec:
        return None
    command = spec.get("command")
    if not isinstance(command, list):
        return None
    for part in command[1:]:
        path = Path(part)
        if path.suffix == ".py" and path.is_file():
            return str(path.resolve())
    return None


class _Job:
    """One submitted provider call. ``future`` stays None while a GPU job waits outside the pool."""

    def __init__(self, key, hardware, submitted_at):
        self.key = key
        self.hardware = hardware
        self.future = None
        self.cancel = threading.Event()
        self.submitted_at = submitted_at
        self.started_at = None
        self.queued_ms = 0
        self.holds_lease = False
        self.queue_closed = False
        self.spec = None
        self.request = None
        self.provenance = None

    def terminal(self):
        if self.future is None:
            return self.queue_closed
        return self.future.done()


class ProviderPool:
    """One pool per server; a job never owns or mutates the live scene.

    GPU work (``hardware`` of gpu, cuda, or mps) takes a single lease. Jobs that
    need it and do not already have a cache hit wait outside the executor, so
    the two workers stay available for CPU jobs. ``timeout_s`` starts when the
    job thread starts, after that wait.
    """

    def __init__(self):
        self._providers = {}
        self._jobs = {}
        self._progress = {}
        self._sched = threading.Lock()
        self._gpu_held_by = None
        self._gpu_queue = []
        self._live_tmp = set()
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="blinder-provider")
        self._root = _default_cache_dir()
        self._explicit = set()
        for name, spec in discover_provider_adapters().items():
            self._providers[name] = spec
        config = os.environ.get("BLINDER_PROVIDERS")
        if not config:
            return
        registry = json.loads(Path(config).read_text(encoding="utf-8"))
        if registry.get("version") != 1:
            raise ValueError("Expected BLINDER_PROVIDERS registry version 1")
        self._root = Path(registry["cache_dir"]).resolve()
        for name, spec in registry["providers"].items():
            _validate_provider_spec(name, spec)
            self._providers[name] = spec
            self._explicit.add(name)

    def catalog(self):
        return {"providers": {
            name: {key: spec[key] for key in ("version", "tasks", "outputs", "parameters", "deterministic",
                                             "hardware", "cost", "timeout_s")
                   if key in spec}
            for name, spec in self._providers.items()
        }}

    def provider_ready(self, name):
        """True when a listed provider can run. Discovery alone is not enough.

        ``BLINDER_PROVIDERS`` entries are explicit, including test stubs.
        Auto-discovered adapters stay in the catalog for doctor, and count as
        ready only when their install check passes.
        """
        spec = self._providers.get(name)
        if not isinstance(spec, dict):
            return False
        if name in self._explicit:
            return True
        adapter = _adapter_path_for(name, spec)
        if not adapter:
            return True
        try:
            module = _load_adapter_module(Path(adapter))
        except Exception:
            return False
        if module is None:
            return False
        settings = _adapter_settings(module)
        return _adapter_install_error(module, settings) is None

    def doctor(self, smoke=False, provider=None, gc=False):
        """Report adapter health. Default smoke is stub/health only and never downloads weights."""
        if not isinstance(smoke, bool):
            raise ValueError("smoke must be a boolean")
        if not isinstance(gc, bool):
            raise ValueError("gc must be a boolean")
        if provider is not None and (not isinstance(provider, str) or not provider):
            raise ValueError("provider must be a nonempty string")
        names = [provider] if provider else sorted(set(self._providers) | set(_DISCOVERED_ADAPTERS))
        if provider and provider not in self._providers and provider not in _DISCOVERED_ADAPTERS:
            adapter_names = {path.stem for path in _adapter_files()}
            if provider not in adapter_names:
                raise ValueError("Unknown provider; inspect the provider catalog")
            names = [provider]
        gpu_held = _PROCESS_GPU_LOCK.locked()
        with self._sched:
            holder = self._gpu_held_by
        reports = {}
        for name in names:
            reports[name] = self._doctor_one(name, smoke=smoke, gpu_held=gpu_held, holder=holder)
        adapters = []
        for path in _adapter_files():
            adapters.append({
                "name": path.stem,
                "path": str(path),
                "print_registry": _adapter_prints_registry(path),
            })
        report = {
            "ok": True,
            "smoke": smoke,
            "gpu_lease": {"held": gpu_held, "holder": holder},
            "providers": reports,
            "adapters": adapters,
        }
        if gc:
            report["gc"] = self.gc_cache()
        return report

    def _doctor_one(self, name, *, smoke, gpu_held, holder):
        spec = self._providers.get(name)
        adapter = _adapter_path_for(name, spec)
        if adapter is None:
            for path in _adapter_files():
                if path.stem == name:
                    adapter = str(path)
                    break
        settings = {}
        install_error = None
        stub = False
        missing: list[str] = []
        if adapter:
            try:
                module = _load_adapter_module(Path(adapter))
            except Exception as exc:
                module = None
                install_error = f"adapter import failed: {exc}"
            if module is not None:
                settings = _adapter_settings(module)
                stub = _settings_stub(settings)
                missing = _missing_paths(settings)
                problem = _adapter_install_error(module, settings)
                if problem:
                    install_error = problem
        hardware = spec.get("hardware") if spec else None
        report = {
            "adapter": adapter,
            "registered": spec is not None,
            "stub": stub,
            "real": (not stub) and install_error is None and bool(adapter),
            "install_error": install_error,
            "missing": missing,
            "hardware": hardware,
            "gpu_lease": {
                "held": gpu_held,
                "holder": holder,
                "required": hardware in _GPU_HARDWARE if isinstance(hardware, str) else False,
            },
            "smoke": "health",
        }
        if stub:
            report["smoke"] = "stub"
        if smoke and spec is not None and install_error is None and not stub:
            # Real inference can pull weights. Keep doctor on health unless the
            # backend is already installed, and still skip a full run here so
            # doctor never downloads models.
            report["smoke"] = "installed"
        elif smoke and stub and spec is not None:
            report["smoke"] = "stub"
        return report

    def gc_cache(self):
        """Remove incomplete or stale cache directories. Leave unrelated files alone."""
        removed: list[str] = []
        root = getattr(self, "_root", None)
        if root is None or not root.is_dir() or root.is_symlink():
            return {"removed": removed}
        busy_keys = self._busy_job_keys()
        for child in list(root.iterdir()):
            if child.is_symlink() or not child.is_dir():
                continue
            name = child.name
            incomplete_tmp = name.startswith("tmp")
            cache_entry = bool(_CACHE_KEY.fullmatch(name))
            if not incomplete_tmp and not cache_entry:
                continue
            resolved = str(child.resolve())
            if incomplete_tmp:
                with self._sched:
                    live_now = set(self._live_tmp)
                    if resolved in live_now or name in live_now:
                        continue
                    shutil.rmtree(child, ignore_errors=True)
                    gone = not child.exists()
                if gone:
                    removed.append(str(child))
                continue
            if name in busy_keys:
                continue
            if not _cache_required_files(child) or self._cache_entry_stale(child) or self._cache_entry_corrupt(child):
                shutil.rmtree(child, ignore_errors=True)
                if not child.exists():
                    removed.append(str(child))
        return {"removed": removed}

    def _busy_job_keys(self):
        busy = set()
        with self._sched:
            jobs = list(self._jobs.values())
        for job in jobs:
            if not job.terminal():
                busy.add(job.key)
        return busy

    def _cache_entry_corrupt(self, root: Path) -> bool:
        name = root.name
        if not _CACHE_KEY.fullmatch(name):
            return True
        try:
            self._restore(name)
        except (OSError, UnicodeError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            return True
        return False

    def _cache_entry_stale(self, root: Path) -> bool:
        try:
            request = json.loads((root / "request.json").read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return True
        if not isinstance(request, dict):
            return True
        spec = self._providers.get(request.get("provider"))
        if not spec:
            return False
        if spec.get("version") != request.get("provider_version"):
            return True
        try:
            recorded = _read_provenance(root)
            return recorded["command"] != _command_provenance(spec["command"])
        except (OSError, ValueError):
            return True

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
        existing = self._jobs.get(key)
        if existing is not None and not existing.terminal():
            return self.status(key)
        # Bound retained job handles, independently of the on-disk artifact cache.
        if len(self._jobs) >= _MAX_JOBS:
            finished = next((k for k, job in self._jobs.items() if job.terminal()), None)
            if finished is None:
                raise ValueError("Provider queue is full")
            del self._jobs[finished]
            self._progress.pop(finished, None)
        self._progress.pop(key, None)
        job = _Job(key, spec.get("hardware") or "cpu", time.monotonic())
        job.spec = spec
        job.request = request
        job.provenance = provenance
        self._jobs[key] = job
        if self._cache_hit(spec, key) or job.hardware not in _GPU_HARDWARE:
            self._launch(job)
        else:
            self._enqueue_gpu(job)
        return self.status(key)

    def _cache_hit(self, spec, key):
        if not spec.get("deterministic", False):
            return False
        final = self._root / key
        if not final.is_dir() or final.is_symlink() or not _cache_required_files(final):
            return False
        try:
            self._restore(key)
        except (OSError, UnicodeError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            return False
        return True

    def _wait_ms(self, job, now=None):
        now = time.monotonic() if now is None else now
        return max(0, int(round((now - job.submitted_at) * 1000)))

    def _launch(self, job):
        with self._sched:
            self._launch_locked(job)

    def _launch_locked(self, job):
        if job.future is not None or job.queue_closed:
            return
        job.future = self._executor.submit(
            self._run, job.spec, job.request, job.key, job.cancel, job.provenance, job)

    def _enqueue_gpu(self, job):
        with self._sched:
            if job.cancel.is_set():
                job.queue_closed = True
                job.queued_ms = self._wait_ms(job)
                return
            if self._gpu_held_by is None:
                self._gpu_held_by = job.key
                job.holds_lease = True
                self._launch_locked(job)
            else:
                self._gpu_queue.append(job.key)

    def _grant_next_locked(self):
        while self._gpu_queue:
            key = self._gpu_queue.pop(0)
            job = self._jobs.get(key)
            if job is None or job.future is not None:
                continue
            if job.cancel.is_set() or job.queue_closed:
                if not job.queue_closed:
                    job.queue_closed = True
                    job.queued_ms = self._wait_ms(job)
                continue
            self._gpu_held_by = key
            job.holds_lease = True
            self._launch_locked(job)
            return

    def _release_gpu(self, key):
        with self._sched:
            job = self._jobs.get(key)
            if job is not None:
                job.holds_lease = False
            if self._gpu_held_by != key:
                return
            self._gpu_held_by = None
            self._grant_next_locked()

    def _mark_started(self, job):
        now = time.monotonic()
        with self._sched:
            if job.started_at is None:
                job.started_at = now
                job.queued_ms = self._wait_ms(job, now)

    def _timing(self, job):
        with self._sched:
            if job.started_at is None and not job.queue_closed:
                queued_ms = self._wait_ms(job)
            else:
                queued_ms = job.queued_ms
            lease = "gpu" if job.holds_lease else None
        return queued_ms, lease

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

    def _run(self, spec, request, key, cancel, provenance, job):
        acquired = False
        try:
            if job.holds_lease:
                _PROCESS_GPU_LOCK.acquire()
                acquired = True
            self._mark_started(job)
            if cancel.is_set():
                return None
            return self._execute(spec, request, key, cancel, provenance)
        finally:
            if acquired:
                _PROCESS_GPU_LOCK.release()
            if job.holds_lease:
                self._release_gpu(key)

    def _execute(self, spec, request, key, cancel, provenance):
        self._root.mkdir(parents=True, exist_ok=True)
        final = self._root / key
        if final.exists():
            if final.is_dir() and not final.is_symlink():
                if _cache_required_files(final):
                    try:
                        return self._restore(key)
                    except (OSError, UnicodeError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                        shutil.rmtree(final, ignore_errors=True)
                else:
                    shutil.rmtree(final, ignore_errors=True)
            else:
                return self._restore(key)

        # Create and register under the scheduler lock so gc_cache cannot
        # observe the new tmp directory before it is marked live.
        with self._sched:
            tmp_cm = tempfile.TemporaryDirectory(dir=self._root)
            root = Path(tmp_cm.name)
            live = str(root.resolve())
            self._live_tmp.add(live)
            self._live_tmp.add(root.name)
        try:
            return self._execute_in(spec, request, key, cancel, provenance, root, final)
        finally:
            with self._sched:
                self._live_tmp.discard(live)
                self._live_tmp.discard(root.name)
            tmp_cm.cleanup()

    def _execute_in(self, spec, request, key, cancel, provenance, root, final):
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
            return {"job_id": job_id, "state": "completed", "queued_ms": 0, "lease": None, **restored}
        job = self._jobs[job_id]
        report = {"job_id": job_id}
        future = job.future
        if future is None:
            report["state"] = "cancelled" if job.queue_closed or job.cancel.is_set() else "queued"
        elif not future.done():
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
        queued_ms, lease = self._timing(job)
        report["queued_ms"] = queued_ms
        report["lease"] = lease
        return report

    def cancel(self, job_id):
        job = self._jobs[job_id]
        job.cancel.set()
        with self._sched:
            queued = job.future is None
            if queued:
                self._drop_queued_locked(job)
            held = job.holds_lease
        if not queued and job.future.cancel() and held:
            with self._sched:
                if job.started_at is None and not job.queue_closed:
                    job.queue_closed = True
                    job.queued_ms = self._wait_ms(job)
            self._release_gpu(job_id)
        return self.status(job_id)

    def _drop_queued_locked(self, job):
        try:
            self._gpu_queue.remove(job.key)
        except ValueError:
            pass
        if job.future is None and not job.queue_closed:
            job.queue_closed = True
            job.queued_ms = self._wait_ms(job)
        if job.holds_lease and self._gpu_held_by == job.key:
            job.holds_lease = False
            self._gpu_held_by = None
            self._grant_next_locked()

    def close(self):
        for key in list(self._jobs):
            self.cancel(key)
        self._executor.shutdown(wait=True, cancel_futures=True)


class MotionProvider:
    """Text-to-motion backend. ``generate`` returns a BVH clip or joint JSON."""

    name = "motion"

    def generate(
        self,
        prompt: str,
        *,
        frames: int = 24,
        fps: float = 24.0,
        seed: int = 0,
        endpoint: str | None = None,
        skeleton=None,
        constraints=None,
        path=None,
        keyframes=None,
    ) -> dict:
        raise NotImplementedError


_MOTION_PROVIDERS: dict[str, MotionProvider] = {}


def register_motion_provider(provider: MotionProvider) -> None:
    if not isinstance(getattr(provider, "name", None), str) or not provider.name:
        raise ValueError("motion provider needs a name")
    _MOTION_PROVIDERS[provider.name] = provider


def motion_provider(name: str) -> MotionProvider:
    _ensure_motion_providers()
    if name not in _MOTION_PROVIDERS:
        known = ", ".join(sorted(_MOTION_PROVIDERS))
        raise ValueError(f"unknown motion provider {name!r}; expected one of {known}")
    return _MOTION_PROVIDERS[name]


def motion_provider_names() -> list[str]:
    _ensure_motion_providers()
    return sorted(_MOTION_PROVIDERS)


class MockMotionProvider(MotionProvider):
    """Deterministic offline walk. The prompt only changes stride and swing."""

    name = "mock"

    def generate(
        self,
        prompt: str,
        *,
        frames: int = 24,
        fps: float = 24.0,
        seed: int = 0,
        endpoint: str | None = None,
        skeleton=None,
        constraints=None,
        path=None,
        keyframes=None,
    ) -> dict:
        import hashlib
        import math

        _ = (endpoint, skeleton, constraints, path, keyframes)
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt must be a nonempty string")
        digest = hashlib.sha256(f"{prompt}:{seed}".encode()).digest()
        swing = 12.0 + digest[0] / 255.0 * 16.0
        stride = 0.02 + digest[1] / 255.0 * 0.04
        rows = []
        for index in range(frames):
            phase = (index / max(frames - 1, 1)) * math.tau
            left = swing * math.sin(phase)
            right = swing * math.sin(phase + math.pi)
            z = index * stride
            rows.append(
                f"0 0.9 {z:.5f} 0 0 0  "
                f"0 {left:.4f} 0  0 {-abs(left) * 0.6:.4f} 0  0 0 0  "
                f"0 {right:.4f} 0  0 {-abs(right) * 0.6:.4f} 0  0 0 0"
            )
        bvh = "\n".join([
            "HIERARCHY",
            "ROOT Hips",
            "{",
            "OFFSET 0.0 0.9 0.0",
            "CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation",
            "JOINT LeftUpLeg",
            "{",
            "OFFSET 0.1 -0.1 0.0",
            "CHANNELS 3 Zrotation Xrotation Yrotation",
            "JOINT LeftLeg",
            "{",
            "OFFSET 0.0 -0.4 0.0",
            "CHANNELS 3 Zrotation Xrotation Yrotation",
            "JOINT LeftFoot",
            "{",
            "OFFSET 0.0 -0.4 0.0",
            "CHANNELS 3 Zrotation Xrotation Yrotation",
            "End Site",
            "{",
            "OFFSET 0.0 -0.05 0.1",
            "}",
            "}",
            "}",
            "}",
            "JOINT RightUpLeg",
            "{",
            "OFFSET -0.1 -0.1 0.0",
            "CHANNELS 3 Zrotation Xrotation Yrotation",
            "JOINT RightLeg",
            "{",
            "OFFSET 0.0 -0.4 0.0",
            "CHANNELS 3 Zrotation Xrotation Yrotation",
            "JOINT RightFoot",
            "{",
            "OFFSET 0.0 -0.4 0.0",
            "CHANNELS 3 Zrotation Xrotation Yrotation",
            "End Site",
            "{",
            "OFFSET 0.0 -0.05 0.1",
            "}",
            "}",
            "}",
            "}",
            "}",
            "MOTION",
            f"Frames: {frames}",
            f"Frame Time: {1.0 / fps:.7f}",
            *rows,
            "",
        ])
        return {"format": "bvh", "bvh": bvh, "fps": fps, "frames": frames, "provider": self.name}


class HttpMotionProvider(MotionProvider):
    """POST a prompt to a text-to-motion HTTP backend and read BVH or joint JSON."""

    name = "http"

    def generate(
        self,
        prompt: str,
        *,
        frames: int = 24,
        fps: float = 24.0,
        seed: int = 0,
        endpoint: str | None = None,
        skeleton=None,
        constraints=None,
        path=None,
        keyframes=None,
    ) -> dict:
        import urllib.request

        endpoint = _motion_endpoint(self.name, endpoint)
        if not isinstance(endpoint, str) or not endpoint.startswith(("http://", "https://")):
            raise ValueError("http motion provider needs an http or https endpoint")
        body = {"prompt": prompt, "frames": frames, "fps": fps, "seed": seed}
        if skeleton is not None:
            body["skeleton"] = skeleton
        if constraints is not None:
            body["constraints"] = constraints
        if path is not None:
            body["path"] = path
        if keyframes is not None:
            body["keyframes"] = keyframes
        payload = json.dumps(body).encode()
        request = urllib.request.Request(endpoint, data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=60) as response:
            body = response.read()
            content = response.headers.get("Content-Type", "")
        text = body.decode("utf-8", errors="replace")
        if "bvh" in content or text.lstrip().startswith("HIERARCHY"):
            return {"format": "bvh", "bvh": text, "fps": fps, "frames": frames, "provider": self.name}
        document = json.loads(text)
        if isinstance(document, dict) and isinstance(document.get("bvh"), str):
            return {"format": "bvh", "bvh": document["bvh"], "fps": float(document.get("fps", fps)), "frames": frames, "provider": self.name}
        if isinstance(document, dict) and isinstance(document.get("joints"), list):
            return {"format": "json", "joints": document["joints"], "fps": float(document.get("fps", fps)), "provider": self.name}
        raise ValueError("motion endpoint must return BVH text or joint JSON")


_MOTION_ALIASES = ("hy-motion", "momask", "mdm", "motiongpt")


def _motion_env_name(alias: str) -> str:
    token = re.sub(r"[^A-Za-z0-9]+", "_", alias).strip("_").upper()
    return f"BLINDER_{token}_ENDPOINT"


def _motion_endpoint(alias: str, endpoint: str | None) -> str | None:
    """Explicit endpoint wins, then the alias env var, then the shared default."""
    if isinstance(endpoint, str) and endpoint.strip():
        return endpoint.strip()
    specific = os.environ.get(_motion_env_name(alias), "").strip()
    if specific:
        return specific
    shared = os.environ.get("BLINDER_MOTION_ENDPOINT", "").strip()
    if shared:
        return shared
    if alias == "http":
        http_default = os.environ.get("BLINDER_HTTP_ENDPOINT", "").strip()
        if http_default:
            return http_default
    return endpoint


def _ensure_motion_providers() -> None:
    if "mock" not in _MOTION_PROVIDERS:
        register_motion_provider(MockMotionProvider())
    if "http" not in _MOTION_PROVIDERS:
        register_motion_provider(HttpMotionProvider())
    # Common backend names share the HTTP contract until a local executable is registered.
    for alias in _MOTION_ALIASES:
        if alias not in _MOTION_PROVIDERS:
            provider = HttpMotionProvider()
            provider.name = alias
            register_motion_provider(provider)
