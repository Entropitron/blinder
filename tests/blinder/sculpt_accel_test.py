#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sculpt accelerator protocol, with a stub helper and no torch.

Loads the adapter by path, the way direct3d_provider_test.py does. The stub
speaks provider protocol v1 (request.json in, arrays and result.json out).
Unconfigured cuda/mps is DEPENDENCY_MISSING. auto falls back to cpu.
This test does not download torch and does not import it.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import time
import types

REPO = Path(__file__).resolve().parents[2]
ADAPTER = REPO / "scripts/blinder_agent_kit/providers/sculpt_accel.py"
README = REPO / "scripts/blinder_agent_kit/providers/README.md"
CONFIG_PATH = "/etc/blinder/sculpt_accel.json"
MODULES = REPO / "scripts" / "modules"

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
    lease = os.environ.get("SCULPT_LEASE_DIR")
    if lease:
        path = Path(lease) / "sculpt.log"
        with path.open("a", encoding="utf-8") as handle:
            handle.write("start %.6f\\n" % time.time())
            handle.flush()
    positions = np.load(found["positions.npy"])
    delta = {"smooth": 0.01, "detail_smooth": 0.02, "inflate": 0.03}[op]
    out = np.array(positions, dtype=np.float64, copy=True)
    out[:, 0] = out[:, 0] + delta
    np.save("positions.npy", out)
    seen = os.environ.get("SCULPT_STUB_SEEN")
    if seen:
        Path(seen).write_text(json.dumps({
            "op": op,
            "device": params.get("device"),
            "inputs": sorted(found),
            "iterations": params.get("iterations"),
            "amount_m": params.get("amount_m"),
        }), encoding="utf-8")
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
    params = request["parameters"]
    root = Path(os.environ["SCULPT_LEASE_DIR"])
    root.mkdir(parents=True, exist_ok=True)
    log = root / (params["token"] + ".log")
    with log.open("a", encoding="utf-8") as handle:
        handle.write("start %.6f\\n" % time.time())
        handle.flush()
    time.sleep(float(params.get("sleep_s", 0)))
    with log.open("a", encoding="utf-8") as handle:
        handle.write("end %.6f\\n" % time.time())
        handle.flush()
    Path("out.bin").write_bytes(b"ok")
    Path("result.json").write_text(
        json.dumps({"version": 1, "artifacts": [{"type": "mesh", "path": "out.bin"}]}),
        encoding="utf-8",
    )
    """
)


def _load_adapter():
    spec = importlib.util.spec_from_file_location("sculpt_accel_adapter", ADAPTER)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {ADAPTER}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _dropped_env() -> dict[str, str]:
    env = os.environ.copy()
    for key in list(env):
        if key.startswith("BLINDER_SCULPT_ACCEL") or key in ("BLINDER_PROVIDER_CACHE", "BLINDER_PROVIDERS"):
            del env[key]
    return env


def _run_adapter(args: list[str], *, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ADAPTER), *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _install_modules():
    """Import sculpt and ProviderPool without executing blinder/__init__.py (no _bpy)."""
    if "blinder.providers" in sys.modules and "blinder.sculpt.accel" in sys.modules:
        return sys.modules["blinder.providers"], sys.modules["blinder.sculpt.accel"], sys.modules["blinder.sculpt.run"]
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
    import blinder.sculpt.run  # package __init__ binds the name run to the function

    return providers, accel, sys.modules["blinder.sculpt.run"]


def _moment(path: Path, kind: str) -> float:
    found = []
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] == kind:
            found.append(float(parts[1]))
    assert found, (path, kind)
    return found[-1]


def _wait_running(pool, job_id: str) -> dict:
    deadline = time.monotonic() + 8
    last = None
    while time.monotonic() < deadline:
        last = pool.status(job_id)
        if last.get("state") == "running" and last.get("lease") == "gpu":
            return last
        if last.get("state") not in ("queued", "running"):
            break
        time.sleep(0.02)
    raise AssertionError(last)


def test_adapter_has_no_torch_import() -> None:
    tree = ast.parse(ADAPTER.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Import):
            assert all(alias.name != "torch" and not alias.name.startswith("torch.") for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            assert node.module != "torch"
    module = _load_adapter()
    assert "torch" not in sys.modules
    assert module.CONFIG_PATH == CONFIG_PATH
    assert module.PARITY_SINGLE_PASS == 1e-6
    assert module.PARITY_ITERATIVE == 1e-5
    assert module.parity_limit("inflate", 2.0) == 2e-6
    assert module.parity_limit("smooth", 2.0) == 2e-5
    assert module.parity_limit("detail_smooth", 2.0) == 2e-5
    assert module.detail_lowpass_float32("cuda", True) is True
    assert module.detail_lowpass_float32("cuda", False) is False
    assert module.detail_lowpass_float32("mps", True) is False
    assert module.detail_lowpass_float32("cpu", True) is False
    readme = README.read_text(encoding="utf-8")
    assert CONFIG_PATH in readme
    assert "/opt/blinder-sculpt-accel" in readme
    assert "Direct3D" in readme


def test_print_registry_and_missing_helper() -> None:
    env = _dropped_env()
    with tempfile.TemporaryDirectory() as tmp_name:
        tmp = Path(tmp_name)
        printed = _run_adapter(["--print-registry"], cwd=tmp, env=env)
        assert printed.returncode == 0, printed.stderr
        assert "Traceback" not in printed.stderr
        document = json.loads(printed.stdout)
        provider = document["providers"]["sculpt_accel"]
        assert provider["hardware"] == "cuda", provider
        assert provider["tasks"] == ["sculpt"]
        assert provider["outputs"] == ["mesh"]
        assert provider["deterministic"] is False
        assert CONFIG_PATH in provider["command"]
        assert provider["command"][0] == sys.executable
        assert "torch" not in printed.stdout

        mps_env = dict(env)
        mps_env["BLINDER_SCULPT_ACCEL_DEVICE"] = "mps"
        mps = _run_adapter(["--print-registry"], cwd=tmp, env=mps_env)
        assert mps.returncode == 0, mps.stderr
        assert json.loads(mps.stdout)["providers"]["sculpt_accel"]["hardware"] == "mps"

        bad_env = dict(env)
        bad_env["BLINDER_SCULPT_ACCEL_DEVICE"] = "cpu"
        bad = _run_adapter(["--print-registry"], cwd=tmp, env=bad_env)
        assert bad.returncode != 0
        assert "cuda or mps" in bad.stderr

        other = _run_adapter(["--config", str(tmp / "other.json")], cwd=tmp, env=env)
        assert other.returncode != 0
        assert CONFIG_PATH in other.stderr

        job = tmp / "job"
        job.mkdir()
        (job / "request.json").write_text(json.dumps({"version": 1, "task": "sculpt", "parameters": {}}), encoding="utf-8")
        missing = _run_adapter([], cwd=job, env=env)
        assert missing.returncode != 0, missing.stdout
        assert "Traceback" not in missing.stderr
        error = json.loads((job / "error.json").read_text(encoding="utf-8"))
        assert "not configured" in error["error"]
        assert CONFIG_PATH in error["error"]
        assert "BLINDER_SCULPT_ACCEL_PYTHON" in error["error"]
        assert "/opt/blinder-sculpt-accel" in error["error"]
        assert not (job / "result.json").exists()

        absent = dict(env)
        absent["BLINDER_SCULPT_ACCEL_PYTHON"] = "/no/such/blinder-sculpt-accel/bin/python"
        named = _run_adapter(["--config", CONFIG_PATH], cwd=job, env=absent)
        assert named.returncode != 0
        assert "not configured" in named.stderr
        assert "torch" not in sys.modules


def test_unconfigured_device(accel, sculpt_run) -> None:
    class Empty:
        def catalog(self):
            return {"providers": {}}

    class Worker:
        providers = Empty()

    cpu = accel.plan_device("cpu", Empty())
    assert cpu.hardware is None and cpu.warning is None and cpu.error is None
    auto = accel.plan_device("auto", Worker.providers)
    assert auto.hardware is None and auto.error is None
    assert auto.warning["code"] == "DEVICE_FALLBACK"
    assert CONFIG_PATH in auto.warning["message"]
    for name in ("cuda", "mps"):
        missing = accel.plan_device(name, Worker.providers)
        assert missing.hardware is None and missing.error["ok"] is False
        assert missing.error["error"]["code"] == "DEPENDENCY_MISSING"
        assert missing.error["error"]["path"] == "device"
        assert CONFIG_PATH in missing.error["error"]["message"]
        assert "not moved" in missing.error["error"]["message"]
        ran = sculpt_run.run(
            Worker(),
            object="NotLookedUp",
            ops=[{"op": "smooth", "iterations": 1}],
            device=name,
        )
        assert ran["ok"] is False and ran["error"]["code"] == "DEPENDENCY_MISSING", ran
        assert ran["error"]["path"] == "device"
    unknown = sculpt_run.run(
        Worker(),
        object="NotLookedUp",
        ops=[{"op": "smooth"}],
        device="vulkan",
    )
    assert unknown["ok"] is False and unknown["error"]["code"] == "INVALID_PARAM", unknown
    assert unknown["error"]["details"]["valid"] == ["auto", "cpu", "cuda", "mps"]
    assert unknown["error"]["path"] == "device"
    numbered = accel.plan_device(1, Empty())
    assert numbered.error["error"]["code"] == "INVALID_PARAM"
    assert accel.parity_limit("inflate", 4.0) == 4e-6
    assert accel.parity_limit("detail_smooth", 4.0) == 4e-5
    assert accel.CONFIG_PATH == CONFIG_PATH


def test_discovered_unconfigured_pool(providers, accel) -> None:
    """Discovery lists sculpt_accel. An unconfigured helper still falls back to cpu."""
    previous = os.environ.pop("BLINDER_PROVIDERS", None)
    dropped = {}
    for key in list(os.environ):
        if key.startswith("BLINDER_SCULPT_ACCEL"):
            dropped[key] = os.environ.pop(key)
    pool = None
    try:
        pool = providers.ProviderPool()
        catalog = pool.catalog()["providers"]
        assert "sculpt_accel" in catalog, catalog
        assert pool.provider_ready("sculpt_accel") is False
        auto = accel.plan_device("auto", pool)
        assert auto.hardware is None and auto.error is None, auto
        assert auto.warning["code"] == "DEVICE_FALLBACK"
        missing = accel.plan_device("cuda", pool)
        assert missing.hardware is None and missing.error["error"]["code"] == "DEPENDENCY_MISSING"
    finally:
        if pool is not None:
            pool._executor.shutdown(wait=False)
        if previous is not None:
            os.environ["BLINDER_PROVIDERS"] = previous
        os.environ.update(dropped)


def _tetra_mesh(np, mesh_mod):
    positions = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.25, 1.0, 0.0],
            [0.25, 0.3, 1.0],
        ],
        dtype=np.float64,
    )
    triangles = np.array([[0, 1, 2], [0, 2, 3], [0, 3, 1], [1, 3, 2]], dtype=np.int32)
    offsets, neighbors, lengths, closed = mesh_mod._build_adjacency(positions, triangles)
    low, high, diagonal = mesh_mod.bbox_of(positions)
    mesh = mesh_mod.MeshArrays(
        positions=positions,
        triangles=triangles,
        offsets=offsets,
        neighbors=neighbors,
        edge_lengths=lengths,
        closed=closed,
        mean_edge_m=float(lengths.mean()) if len(lengths) else 0.0,
        bbox_min=low,
        bbox_max=high,
        diagonal_m=diagonal,
    )
    return positions, mesh


def test_cpu_refactor_still_matches(np, ops, mesh_mod) -> None:
    positions, mesh = _tetra_mesh(np, mesh_mod)
    weights = np.ones((4,), dtype=np.float64)
    weights[0] = 0.0
    moved, warning, info = ops.apply_op(
        {"op": "smooth", "method": "laplacian", "iterations": 3, "lambda": 0.5},
        positions,
        mesh,
        weights,
        "ops[0]",
    )
    assert warning is None and info is None
    assert np.array_equal(moved[0], positions[0])
    assert not np.array_equal(moved[1], positions[1])
    held, held_warning = ops._detail(
        {"op": "detail_smooth", "cutoff": 0.2, "strength": 0},
        positions,
        mesh,
        weights,
        "ops[0]",
    )
    assert held_warning is None
    assert np.array_equal(held, positions)
    # 64 float32 umbrella steps stay inside the iterative parity band. That is
    # the CUDA detail_smooth low-pass. Float64 on a 5070 was about 102 s.
    count = 48
    angles = np.linspace(0.0, 2.0 * np.pi, count, endpoint=False)
    base = np.column_stack((np.cos(angles), np.sin(angles), 0.02 * np.sin(angles * 5.0))).astype(np.float64)
    offsets = np.arange(0, count * 2 + 1, 2, dtype=np.int64)
    neighbors = np.empty((count * 2,), dtype=np.int64)
    for index in range(count):
        neighbors[2 * index] = (index - 1) % count
        neighbors[2 * index + 1] = (index + 1) % count
    wide = base.copy()
    narrow = base.astype(np.float32)
    for _ in range(64):
        wide = mesh_mod.umbrella_once(wide, offsets, neighbors)
        narrow = mesh_mod.umbrella_once(narrow, offsets, neighbors)
    gap = float(np.max(np.abs(wide - narrow.astype(np.float64))))
    diagonal = float(np.linalg.norm(base.max(axis=0) - base.min(axis=0)))
    assert gap < 1e-5 * diagonal, (gap, diagonal)


def test_stub_protocol_and_lease(providers, accel, adapter) -> None:
    import numpy as np
    import blinder.sculpt.mesh as mesh_mod

    with tempfile.TemporaryDirectory() as tmp_name:
        root = Path(tmp_name)
        stub = root / "stub_helper.py"
        holder = root / "holder.py"
        stub.write_text(STUB, encoding="utf-8")
        holder.write_text(HOLDER, encoding="utf-8")
        lease = root / "lease"
        lease.mkdir()
        seen = root / "seen.json"
        cache = root / "cache"
        registry = root / "providers.json"
        holder_schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["token"],
            "properties": {
                "token": {"type": "string"},
                "sleep_s": {"type": "number", "minimum": 0, "maximum": 30},
            },
        }
        registry.write_text(json.dumps({
            "version": 1,
            "cache_dir": str(cache),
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
        os.environ["SCULPT_LEASE_DIR"] = str(lease)
        os.environ["SCULPT_STUB_SEEN"] = str(seen)
        try:
            pool = providers.ProviderPool()
            catalog = pool.catalog()["providers"]
            assert catalog["sculpt_accel"]["hardware"] == "cuda"
            assert catalog["holder"]["hardware"] == "cuda"
            assert "command" not in catalog["sculpt_accel"]
            plan = accel.plan_device("auto", pool)
            assert plan.hardware == "cuda" and plan.warning is None and plan.error is None
            explicit = accel.plan_device("cpu", pool)
            assert explicit.hardware is None and explicit.warning is None
            wrong = accel.plan_device("mps", pool)
            assert wrong.error["error"]["code"] == "DEPENDENCY_MISSING"

            positions, mesh = _tetra_mesh(np, mesh_mod)
            weights = np.ones((4,), dtype=np.float64)
            holder_job = pool.submit("holder", "hold", parameters={"token": "gpu", "sleep_s": 0.8})
            running = _wait_running(pool, holder_job["job_id"])
            assert running["lease"] == "gpu"
            updated, warning, info, queued_ms = accel.apply(
                pool,
                "cuda",
                {"op": "smooth", "method": "laplacian", "iterations": 2, "lambda": 0.5},
                positions,
                mesh,
                weights,
                "ops[0]",
            )
            assert warning is None and info is None
            assert queued_ms >= 200, queued_ms
            assert np.allclose(updated[:, 0], positions[:, 0] + 0.01)
            payload = json.loads(seen.read_text(encoding="utf-8"))
            assert payload["op"] == "smooth" and payload["device"] == "cuda"
            assert payload["iterations"] == 2
            assert payload["inputs"] == [
                "neighbors.npy",
                "offsets.npy",
                "positions.npy",
                "triangles.npy",
                "weights.npy",
            ]
            gap = _moment(lease / "sculpt.log", "start") - _moment(lease / "gpu.log", "end")
            assert gap >= -0.05, gap
            done = pool.status(holder_job["job_id"])
            assert done["state"] == "completed" and done["lease"] is None

            inflated, _, _, _ = accel.apply(
                pool,
                "cuda",
                {"op": "inflate", "amount_m": 0.01},
                positions,
                mesh,
                weights,
                "ops[0]",
            )
            assert np.allclose(inflated[:, 0], positions[:, 0] + 0.03)
            start = np.array(positions, dtype=np.float32)
            assert accel.base_unchanged(start, start.copy())
            changed = start.copy()
            changed[0, 0] += np.float32(1.0)
            refusal = accel.base_changed_error("abc123", "def456")
            assert refusal["ok"] is False
            assert refusal["error"]["code"] == "BASE_CHANGED"
            assert "abc123" in refusal["error"]["message"]
            assert refusal["error"]["details"] == {"base_hash": "abc123", "mesh_hash": "def456"}
            assert accel.base_unchanged(start, changed) is False
        finally:
            if previous is None:
                os.environ.pop("BLINDER_PROVIDERS", None)
            else:
                os.environ["BLINDER_PROVIDERS"] = previous
            os.environ.pop("SCULPT_LEASE_DIR", None)
            os.environ.pop("SCULPT_STUB_SEEN", None)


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


def main() -> int:
    _ensure_numpy()
    assert "torch" not in sys.modules
    test_adapter_has_no_torch_import()
    test_print_registry_and_missing_helper()
    providers, accel, sculpt_run = _install_modules()
    import numpy as np
    import blinder.sculpt.mesh as mesh_mod
    import blinder.sculpt.ops as ops

    test_unconfigured_device(accel, sculpt_run)
    test_discovered_unconfigured_pool(providers, accel)
    test_cpu_refactor_still_matches(np, ops, mesh_mod)
    adapter = _load_adapter()
    test_stub_protocol_and_lease(providers, accel, adapter)
    assert "torch" not in sys.modules
    print("[PASS] sculpt_accel registry, missing helper, stub protocol, GPU lease")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
