#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Async sculpt jobs, with a stub helper and no torch.

The host Python on the Linux runner has no numpy. ``run_suite.py`` still
launches this file with that interpreter and passes the blinder binary, so
this re-execs with the bundled interpreter beside that binary. It is not
marked pure-python: that would drop the binary path.

CI does not download torch. cpu and an unconfigured auto stay synchronous.
A stub helper proves status, cancel, a single commit, and EPOCH_MISMATCH.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import textwrap
import time
import types

REPO = Path(__file__).resolve().parents[2]
ADAPTER = REPO / "scripts/blinder_agent_kit/providers/sculpt_accel.py"
MODULES = REPO / "scripts" / "modules"
CONFIG_PATH = "/etc/blinder/sculpt_accel.json"

BASE = None
LOOP_VERTS = None

STUB = textwrap.dedent(
    """\
    import json
    import os
    import time
    from pathlib import Path

    import numpy as np

    request = json.loads(Path("request.json").read_text(encoding="utf-8"))
    params = request["parameters"]
    op = params["op"]
    found = {Path(item["path"]).name: Path(item["path"]) for item in request["inputs"]}
    needed = ("positions.npy", "offsets.npy", "neighbors.npy", "triangles.npy", "weights.npy")
    missing = [name for name in needed if name not in found]
    if missing:
        Path("error.json").write_text(json.dumps({"error": "missing " + ",".join(missing)}), encoding="utf-8")
        raise SystemExit(1)
    started = os.environ.get("SCULPT_STUB_STARTED")
    if started:
        Path(started).write_text("started", encoding="utf-8")
    release = os.environ.get("SCULPT_STUB_RELEASE")
    if release:
        deadline = time.time() + 8
        while not Path(release).exists() and time.time() < deadline:
            time.sleep(0.02)
    positions = np.load(found["positions.npy"])
    delta = {"smooth": 0.01, "detail_smooth": 0.02, "inflate": 0.03}[op]
    out = np.array(positions, dtype=np.float64, copy=True)
    out[:, 0] = out[:, 0] + delta
    np.save("positions.npy", out)
    seen = os.environ.get("SCULPT_STUB_SEEN")
    if seen:
        Path(seen).write_text(json.dumps({"op": op, "device": params.get("device")}), encoding="utf-8")
    Path("result.json").write_text(json.dumps({
        "version": 1,
        "artifacts": [{"type": "mesh", "path": "positions.npy"}],
        "metadata": {"device": params.get("device"), "op": op, "stub": True},
    }), encoding="utf-8")
    """
)

HOLDER = textwrap.dedent(
    """\
    import json
    import os
    import time
    from pathlib import Path

    request = json.loads(Path("request.json").read_text(encoding="utf-8"))
    release = os.environ.get("SCULPT_HOLDER_RELEASE")
    deadline = time.time() + 8
    while release and not Path(release).exists() and time.time() < deadline:
        time.sleep(0.02)
    Path("out.bin").write_bytes(b"ok")
    Path("result.json").write_text(
        json.dumps({"version": 1, "artifacts": [{"type": "mesh", "path": "out.bin"}]}),
        encoding="utf-8",
    )
    """
)


class _Coords:
    def __init__(self, coords: np.ndarray):
        self.coords = np.array(coords, dtype=np.float32, copy=True)

    def __len__(self):
        return int(self.coords.shape[0])

    def foreach_get(self, attr, out):
        if attr != "co":
            raise AssertionError(attr)
        flat = np.ascontiguousarray(self.coords, dtype=out.dtype).reshape(-1)
        out[:] = flat

    def foreach_set(self, attr, values):
        if attr != "co":
            raise AssertionError(attr)
        self.coords = np.array(values, dtype=np.float32, copy=True).reshape((-1, 3))


class _Polygons:
    def __init__(self):
        self.loop_start = np.array([0, 3, 6, 9], dtype=np.int32)
        self.loop_total = np.array([3, 3, 3, 3], dtype=np.int32)

    def __len__(self):
        return 4

    def foreach_get(self, attr, out):
        source = self.loop_start if attr == "loop_start" else self.loop_total
        out[:] = source


class _Loops:
    def __len__(self):
        return int(LOOP_VERTS.shape[0])

    def foreach_get(self, attr, out):
        if attr != "vertex_index":
            raise AssertionError(attr)
        out[:] = LOOP_VERTS


class _Mesh:
    def __init__(self, coords: np.ndarray):
        self.vertices = _Coords(coords)
        self.polygons = _Polygons()
        self.loops = _Loops()
        self.updates = 0

    def update(self):
        self.updates += 1


class _Obj:
    def __init__(self, name: str, coords: np.ndarray):
        self.name = name
        self.type = "MESH"
        self.data = _Mesh(coords)


class _Objects:
    def __init__(self):
        self._items = {}

    def get(self, name):
        return self._items.get(name)


class _EmptyPool:
    def catalog(self):
        return {"providers": {}}


class _Worker:
    def __init__(self, pool=None):
        self.providers = pool if pool is not None else _EmptyPool()


def _load_adapter():
    spec = importlib.util.spec_from_file_location("sculpt_accel_adapter", ADAPTER)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {ADAPTER}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_modules():
    if "blinder.sculpt.jobs" in sys.modules and "blinder.providers" in sys.modules:
        return (
            sys.modules["blinder.providers"],
            sys.modules["blinder.sculpt.accel"],
            sys.modules["blinder.sculpt.run"],
            sys.modules["blinder.sculpt.jobs"],
        )
    sys.path.insert(0, str(MODULES))
    blinder = types.ModuleType("blinder")
    blinder.__path__ = [str(MODULES / "blinder")]
    blinder.__package__ = "blinder"
    sys.modules["blinder"] = blinder

    def _sha256_file(path) -> str:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(65536)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()

    export = types.ModuleType("blinder.export")
    export.__package__ = "blinder"
    export._sha256_file = _sha256_file
    sys.modules["blinder.export"] = export

    schema_path = MODULES / "blinder" / "scene_ir_schema.py"
    spec = importlib.util.spec_from_file_location("blinder.scene_ir_schema", schema_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {schema_path}")
    schema = importlib.util.module_from_spec(spec)
    schema.__package__ = "blinder"
    sys.modules["blinder.scene_ir_schema"] = schema
    spec.loader.exec_module(schema)

    import blinder.providers as providers
    import blinder.sculpt.accel as accel
    import blinder.sculpt.run  # package __init__ binds run; the module stays in sys.modules
    import blinder.sculpt.jobs as jobs

    return providers, accel, sys.modules["blinder.sculpt.run"], jobs


def _scene(names: list[str]):
    import blinder

    objects = _Objects()
    blinder.data = types.SimpleNamespace(objects=objects)
    found = {}
    for name in names:
        obj = _Obj(name, BASE)
        objects._items[name] = obj
        found[name] = obj
    return found


def _read(obj) -> np.ndarray:
    return np.array(obj.data.vertices.coords, dtype=np.float32, copy=True)


def _reset(obj) -> np.ndarray:
    obj.data.vertices.coords = np.array(BASE, dtype=np.float32, copy=True)
    obj.data.updates = 0
    return _read(obj)


def _bundled_python(blinder: Path) -> Path | None:
    """Python next to an installed ``blinder`` binary. That interpreter has numpy."""
    root = blinder.resolve().parent
    directories = [root / "resources" / "python" / "bin", root / "python" / "bin"]
    for directory in directories:
        for name in ("python3.13", "python3"):
            candidate = directory / name
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate
        if directory.is_dir():
            found = [
                path for path in sorted(directory.glob("python3*"))
                if path.is_file() and os.access(path, os.X_OK)
            ]
            if found:
                return found[-1]
    return None


def _ensure_numpy() -> None:
    """Use this Python when it has numpy. Otherwise re-exec with Blender's.

    ``run_suite.py`` launches this file with the host interpreter and passes
    the ``blinder`` binary. The Linux runner's host Python does not have
    numpy. The full agent install does, beside that binary.
    """
    try:
        import numpy  # noqa: F401
    except ImportError:
        pass
    else:
        return
    if len(sys.argv) < 2:
        raise SystemExit(
            "numpy is not installed for this Python. "
            "Pass the blinder binary so the test can use its bundled interpreter."
        )
    python = _bundled_python(Path(sys.argv[1]))
    if python is None:
        raise SystemExit(f"numpy is missing and no bundled Python was found beside {sys.argv[1]}")
    script = str(Path(__file__).resolve())
    os.execv(str(python), [str(python), script, *sys.argv[1:]])


def _async_run(sculpt_run, worker, obj_name, **kwargs):
    arguments = {
        "object": obj_name,
        "ops": [{"op": "smooth"}],
        "device": "cuda",
        "checkpoint": False,
    }
    arguments.update(kwargs)
    arguments["async"] = True
    return sculpt_run.run(worker, **arguments)


def test_registration(production, schema_error) -> None:
    operation = production.TOOLS["blinder_sculpt_job"]
    assert operation.method == "sculpt.job"
    assert operation.method.count(".") == 1
    assert set(operation.properties) == {"job_id", "action"}
    sculpt = production.TOOLS["blinder_sculpt"]
    assert "async" in sculpt.properties
    try:
        operation.invoke({"job_id": "x", "action": "status", "nope": 1}, _Worker())
    except schema_error as exc:
        text = str(exc)
        assert "nope" in text
        assert "job_id" in text and "action" in text
    else:
        raise AssertionError("unknown key was accepted")
    report = operation.invoke({"job_id": "missing-job", "action": "sideways"}, _Worker())
    assert report["ok"] is False
    assert report["error"]["code"] == "INVALID_PARAM"
    assert report["error"]["details"]["valid"] == ["status", "cancel", "result"]
    assert "status" in report["error"]["message"]
    assert "cancel" in report["error"]["message"]
    assert "result" in report["error"]["message"]


def test_helper_absent(accel, sculpt_run, jobs, obj) -> None:
    start = _reset(obj)
    worker = _Worker()
    missing = _async_run(sculpt_run, worker, obj.name, device="cuda")
    assert missing["ok"] is False and missing["error"]["code"] == "DEPENDENCY_MISSING", missing
    assert "job_id" not in missing
    assert CONFIG_PATH in missing["error"]["message"]
    assert np.array_equal(_read(obj), start)
    assert obj.data.updates == 0
    assert not jobs._JOBS

    auto = _async_run(sculpt_run, worker, obj.name, device="auto")
    assert auto["ok"] is True and auto["committed"] is True, auto
    assert "job_id" not in auto
    assert auto["device"]["used"] == "cpu"
    assert any(item.get("code") == "DEVICE_FALLBACK" for item in auto["warnings"])
    assert not np.array_equal(_read(obj), start)
    assert not jobs._JOBS

    cpu_start = _reset(obj)
    cpu = _async_run(sculpt_run, worker, obj.name, device="cpu")
    assert cpu["ok"] is True and cpu["committed"] is True and "job_id" not in cpu, cpu
    assert cpu["device"]["used"] == "cpu"
    assert not any(item.get("code") == "DEVICE_FALLBACK" for item in cpu["warnings"])
    assert not np.array_equal(_read(obj), cpu_start)

    untouched = _reset(obj)
    bad_async = sculpt_run.run(
        worker,
        object=obj.name,
        ops=[{"op": "smooth"}],
        device="cpu",
        checkpoint=False,
        **{"async": "yes"},
    )
    assert bad_async["ok"] is False and bad_async["error"]["code"] == "INVALID_PARAM", bad_async
    assert bad_async["error"]["path"] == "async"
    unknown = sculpt_run.run(
        worker,
        object=obj.name,
        ops=[{"op": "smooth"}],
        checkpoint=False,
        nope=1,
    )
    assert unknown["error"]["code"] == "INVALID_PARAM"
    assert "async" in unknown["error"]["details"]["valid_keys"]
    assert np.array_equal(_read(obj), untouched)
    assert obj.data.updates == 0
    refusal = accel.base_changed_error("abc123", "def456")
    assert refusal["error"]["code"] == "BASE_CHANGED"
    assert "abc123" in refusal["error"]["message"]
    mismatch = accel.epoch_mismatch_error("abc123", "def456")
    assert mismatch["error"]["code"] == "EPOCH_MISMATCH"
    assert "abc123" in mismatch["error"]["message"]
    assert mismatch["error"]["details"]["base_hash"] == "abc123"


def _poll_status(jobs, worker, job_id: str, want: str, flag: Path | None = None):
    deadline = time.monotonic() + 8
    last = None
    while time.monotonic() < deadline:
        last = jobs.job(worker, job_id, "status")
        if last.get("state") == want and (flag is None or flag.is_file()):
            return last
        if last.get("state") in ("failed", "cancelled") or (
            want == "running" and last.get("state") == "completed"
        ):
            break
        time.sleep(0.02)
    raise AssertionError(last)


def test_stub_jobs(providers, accel, sculpt_run, jobs, adapter, obj) -> None:
    with tempfile.TemporaryDirectory() as tmp_name:
        root = Path(tmp_name)
        stub = root / "stub_helper.py"
        holder = root / "holder.py"
        stub.write_text(STUB, encoding="utf-8")
        holder.write_text(HOLDER, encoding="utf-8")
        registry = root / "providers.json"
        holder_schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["token"],
            "properties": {"token": {"type": "string"}},
        }
        registry.write_text(json.dumps({
            "version": 1,
            "cache_dir": str(root / "cache"),
            "providers": {
                "holder": {
                    "command": [sys.executable, str(holder)],
                    "version": "1.0.0",
                    "tasks": ["hold"],
                    "outputs": ["mesh"],
                    "deterministic": False,
                    "timeout_s": 30,
                    "hardware": "cuda",
                    "parameters": holder_schema,
                },
                "sculpt_accel": {
                    "command": [sys.executable, str(stub)],
                    "version": adapter.VERSION,
                    "tasks": ["sculpt"],
                    "outputs": ["mesh"],
                    "deterministic": False,
                    "timeout_s": 30,
                    "hardware": "cuda",
                    "parameters": adapter.PARAMETER_SCHEMA,
                },
            },
        }), encoding="utf-8")
        previous = os.environ.get("BLINDER_PROVIDERS")
        os.environ["BLINDER_PROVIDERS"] = str(registry)
        saved = {
            key: os.environ.get(key)
            for key in ("SCULPT_STUB_RELEASE", "SCULPT_STUB_STARTED", "SCULPT_STUB_SEEN", "SCULPT_HOLDER_RELEASE")
        }
        pool = None
        try:
            for key in saved:
                os.environ.pop(key, None)
            pool = providers.ProviderPool()
            worker = _Worker(pool)
            assert accel.plan_device("auto", pool).hardware == "cuda"
            assert accel.CONFIG_PATH == CONFIG_PATH

            start = _reset(obj)
            sync = sculpt_run.run(
                worker,
                object=obj.name,
                ops=[{"op": "smooth"}],
                device="cuda",
                checkpoint=False,
            )
            assert sync["ok"] is True and sync["committed"] is True, sync
            assert "job_id" not in sync
            assert sync["device"]["used"] == "cuda"
            assert np.allclose(_read(obj)[:, 0], start[:, 0] + np.float32(0.01))
            assert obj.data.updates == 1

            start = _reset(obj)
            begun = _async_run(sculpt_run, worker, obj.name)
            assert begun["ok"] is True and begun["committed"] is False, begun
            assert isinstance(begun["job_id"], str) and begun["job_id"]
            assert np.array_equal(_read(obj), start)
            assert obj.data.updates == 0
            ready = _poll_status(jobs, worker, begun["job_id"], "completed")
            assert ready["committed"] is False
            assert ready["action"] == "status"
            assert np.array_equal(_read(obj), start) and obj.data.updates == 0
            first = jobs.job(worker, begun["job_id"], "result")
            assert first["ok"] is True and first["committed"] is True, first
            assert first["job_id"] == begun["job_id"]
            assert first["device"]["used"] == "cuda"
            moved = _read(obj)
            assert np.allclose(moved[:, 0], start[:, 0] + np.float32(0.01))
            assert obj.data.updates == 1
            second = jobs.job(worker, begun["job_id"], "result")
            assert second == first
            assert np.array_equal(_read(obj), moved)
            assert obj.data.updates == 1

            start = _reset(obj)
            dry = _async_run(sculpt_run, worker, obj.name, dry_run=True)
            assert dry["committed"] is False and dry["job_id"]
            assert np.array_equal(_read(obj), start)
            dry_result = jobs.job(worker, dry["job_id"], "result")
            assert dry_result["ok"] is True and dry_result["committed"] is False, dry_result
            assert np.array_equal(_read(obj), start) and obj.data.updates == 0
            assert jobs.job(worker, dry["job_id"], "result") == dry_result
            assert obj.data.updates == 0

            start = _reset(obj)
            stale = _async_run(sculpt_run, worker, obj.name)
            assert np.array_equal(_read(obj), start)
            _poll_status(jobs, worker, stale["job_id"], "completed")
            assert np.array_equal(_read(obj), start) and obj.data.updates == 0
            mutated = _read(obj)
            mutated = mutated.copy()
            mutated[0, 0] = mutated[0, 0] + np.float32(1.0)
            obj.data.vertices.coords = mutated
            refused = jobs.job(worker, stale["job_id"], "result")
            assert refused["ok"] is False, refused
            assert refused["error"]["code"] == "EPOCH_MISMATCH"
            base_hash = stale["determinism"]["base_hash"]
            assert refused["error"]["details"]["base_hash"] == base_hash
            assert base_hash in refused["error"]["message"]
            assert refused["error"]["details"]["mesh_hash"] != base_hash
            assert np.array_equal(_read(obj), mutated)
            assert obj.data.updates == 0
            assert jobs.job(worker, stale["job_id"], "result") == refused
            assert np.array_equal(_read(obj), mutated) and obj.data.updates == 0

            start = _reset(obj)
            release = root / "release"
            started_flag = root / "started"
            os.environ["SCULPT_STUB_RELEASE"] = str(release)
            os.environ["SCULPT_STUB_STARTED"] = str(started_flag)
            gated = _async_run(sculpt_run, worker, obj.name)
            running = _poll_status(jobs, worker, gated["job_id"], "running", started_flag)
            assert running["lease"] == "gpu", running
            assert running["committed"] is False
            assert started_flag.is_file()
            assert np.array_equal(_read(obj), start) and obj.data.updates == 0
            bad_action = jobs.job(worker, gated["job_id"], "explode")
            assert bad_action["error"]["code"] == "INVALID_PARAM"
            assert bad_action["error"]["details"]["valid"] == ["status", "cancel", "result"]
            bad_key = jobs.job(worker, gated["job_id"], "status", nope=1)
            assert bad_key["error"]["code"] == "INVALID_PARAM"
            assert bad_key["error"]["details"]["valid_keys"] == ["job_id", "action"]
            assert "job_id" in bad_key["error"]["message"] and "action" in bad_key["error"]["message"]
            assert np.array_equal(_read(obj), start) and obj.data.updates == 0
            status = jobs.job(worker, gated["job_id"], "status")
            assert status["state"] == "running" and status["committed"] is False
            cancelled = jobs.job(worker, gated["job_id"], "cancel")
            assert cancelled["ok"] is True and cancelled["state"] == "cancelled" and cancelled["committed"] is False
            assert np.array_equal(_read(obj), start) and obj.data.updates == 0
            after_cancel = jobs.job(worker, gated["job_id"], "status")
            assert after_cancel["state"] == "cancelled" and after_cancel["committed"] is False
            assert np.array_equal(_read(obj), start)

            os.environ.pop("SCULPT_STUB_RELEASE", None)
            os.environ.pop("SCULPT_STUB_STARTED", None)
            alongside = root / "alongside"
            hold_release = root / "hold-release"
            os.environ["SCULPT_STUB_STARTED"] = str(alongside)
            os.environ["SCULPT_HOLDER_RELEASE"] = str(hold_release)
            held = pool.submit("holder", "hold", parameters={"token": "gpu"})
            deadline = time.monotonic() + 8
            holder_state = None
            while time.monotonic() < deadline:
                holder_state = pool.status(held["job_id"])
                if holder_state.get("state") == "running" and holder_state.get("lease") == "gpu":
                    break
                time.sleep(0.02)
            else:
                raise AssertionError(holder_state)
            start = _reset(obj)
            queued = _async_run(sculpt_run, worker, obj.name)
            queued_status = jobs.job(worker, queued["job_id"], "status")
            assert queued_status["state"] == "queued", queued_status
            assert queued_status.get("lease") is None
            assert queued_status["committed"] is False
            assert not alongside.exists()
            assert np.array_equal(_read(obj), start) and obj.data.updates == 0
            dropped = jobs.job(worker, queued["job_id"], "cancel")
            assert dropped["state"] == "cancelled" and dropped["committed"] is False
            time.sleep(0.05)
            assert not alongside.exists()
            assert np.array_equal(_read(obj), start) and obj.data.updates == 0
            hold_release.write_text("go", encoding="utf-8")
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                holder_state = pool.status(held["job_id"])
                if holder_state.get("state") not in ("queued", "running"):
                    break
                time.sleep(0.02)
            assert holder_state["state"] == "completed", holder_state
            assert not alongside.exists()
        finally:
            if pool is not None:
                pool.close()
            if previous is None:
                os.environ.pop("BLINDER_PROVIDERS", None)
            else:
                os.environ["BLINDER_PROVIDERS"] = previous
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def main() -> int:
    _ensure_numpy()
    global np, BASE, LOOP_VERTS
    import numpy as np
    BASE = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.25, 1.0, 0.0],
            [0.25, 0.3, 1.0],
        ],
        dtype=np.float32,
    )
    LOOP_VERTS = np.array([0, 1, 2, 0, 2, 3, 0, 3, 1, 1, 3, 2], dtype=np.int32)
    assert "torch" not in sys.modules
    providers, accel, sculpt_run, jobs = _install_modules()
    import blinder.production as production
    from blinder.scene_ir_schema import SceneIRSchemaError

    objects = _scene(["Tetra"])
    test_registration(production, SceneIRSchemaError)
    test_helper_absent(accel, sculpt_run, jobs, objects["Tetra"])
    adapter = _load_adapter()
    assert adapter.CONFIG_PATH == CONFIG_PATH
    test_stub_jobs(providers, accel, sculpt_run, jobs, adapter, objects["Tetra"])
    assert "torch" not in sys.modules
    print("[PASS] sculpt_job status, cancel, result, epoch mismatch, helper absent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
