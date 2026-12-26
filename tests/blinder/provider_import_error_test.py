#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Provider status must not report a failed scene import as completed success.

Usage:
    python3 tests/blinder/provider_import_error_test.py
    python3 tests/blinder/provider_import_error_test.py /path/to/blinder
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ADAPTER = REPO / "scripts/blinder_agent_kit/providers/kimodo.py"
MODULES = REPO / "scripts" / "modules"
CORE_PATH = MODULES / "blinder" / "ops_registry" / "core.py"

BVH = "\n".join([
    "HIERARCHY",
    "ROOT Hips",
    "{",
    "OFFSET 0.0 0.9 0.0",
    "CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation",
    "End Site",
    "{",
    "OFFSET 0.0 0.05 0.0",
    "}",
    "}",
    "MOTION",
    "Frames: 1",
    "Frame Time: 0.0333333",
    "0 0.9 0 0 0 0",
    "",
])


def load_core():
    """Import the status helpers without starting Blinder."""
    if str(MODULES) not in sys.path:
        sys.path.insert(0, str(MODULES))
    if "blinder" not in sys.modules:
        package = types.ModuleType("blinder")
        package.__path__ = [str(MODULES / "blinder")]
        package.__package__ = "blinder"
        sys.modules["blinder"] = package
    if "blinder.ops_registry" not in sys.modules:
        ops = types.ModuleType("blinder.ops_registry")
        ops.__path__ = [str(MODULES / "blinder" / "ops_registry")]
        ops.__package__ = "blinder.ops_registry"
        sys.modules["blinder.ops_registry"] = ops
    return importlib.import_module("blinder.ops_registry.core")


def install_module(name: str, **attrs):
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    sys.modules[name] = module
    parent_name, _, child = name.rpartition(".")
    parent = sys.modules.get(parent_name)
    if parent is not None:
        setattr(parent, child, module)
    return module


def write_job(root: Path, provider: str, parameters: dict, artifacts: dict[str, str], adapter: str | None = None) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    request = {
        "version": 1,
        "provider": provider,
        "provider_version": "1.0.0",
        "task": "generate",
        "parameters": parameters,
        "inputs": [],
    }
    (root / "request.json").write_text(json.dumps(request), encoding="utf-8")
    written = []
    for name, contents in artifacts.items():
        path = root / name
        path.write_text(contents, encoding="utf-8")
        written.append({"path": name, "absolute_path": str(path), "type": "motion"})
    result = {
        "artifacts": written,
        "metadata": {"adapter": adapter or provider},
    }
    (root / "result.json").write_text(json.dumps(result), encoding="utf-8")
    return {
        "job_id": "job-1",
        "state": "completed",
        "directory": str(root),
        "result": result,
        "queued_ms": 0,
        "lease": None,
    }


def assert_failed_import(report: dict, root: Path) -> None:
    assert report.get("import_error"), report
    assert report.get("state") == "failed", report
    assert report.get("ok") is False, report
    assert report.get("result", {}).get("artifacts"), report
    assert not (root / "scene_import.json").is_file(), "failed import wrote scene_import.json"


def test_helpers() -> None:
    core = load_core()
    missing = "MissingRig"

    def missing_retarget(target, **_kwargs):
        raise ValueError(f"target armature {target!r} was not found")

    def missing_apply(mesh, prediction, **_kwargs):
        raise ValueError(f"mesh {mesh!r} was not found")

    def missing_lipsync(name, **_kwargs):
        raise ValueError(f"target {name!r} was not found")

    class MissingWeights(FileNotFoundError):
        pass

    def missing_prediction(_directory, _parameters):
        raise MissingWeights("GNM archive not found: missing.npz")

    install_module("blinder.retarget", retarget=missing_retarget)
    install_module("blinder.video_motion", ingest=missing_retarget)
    install_module("blinder.neural_rig", apply_prediction=missing_apply)
    gnm = sys.modules.get("blinder.gnm")
    if gnm is None:
        gnm = types.ModuleType("blinder.gnm")
        gnm.__path__ = [str(MODULES / "blinder" / "gnm")]
        gnm.__package__ = "blinder.gnm"
        sys.modules["blinder.gnm"] = gnm
        sys.modules["blinder"].gnm = gnm
    install_module("blinder.gnm.lipsync", lipsync=missing_lipsync)
    install_module("blinder.gnm.ingest", import_prediction=missing_prediction)
    install_module("blinder.gnm.registry", MissingWeights=MissingWeights)

    root = Path(tempfile.mkdtemp(prefix="blinder_provider_import_error_"))
    try:
        motion_dir = root / "kimodo"
        motion = write_job(
            motion_dir,
            "kimodo",
            {"prompt": "walk", "import_motion": True, "target": missing},
            {"generated.bvh": BVH},
        )
        failed_motion = core._import_animation_jobs(dict(motion))
        assert_failed_import(failed_motion, motion_dir)
        assert missing in failed_motion["import_error"]
        again = core._import_animation_jobs(dict(motion))
        assert_failed_import(again, motion_dir)

        pose_dir = root / "mocap"
        pose = write_job(
            pose_dir,
            "mocap_anything",
            {"import_motion": True, "target": missing},
            {"pose.json": "{}"},
        )
        failed_pose = core._import_animation_jobs(dict(pose))
        assert_failed_import(failed_pose, pose_dir)

        rig_dir = root / "skintokens"
        rig = write_job(
            rig_dir,
            "skintokens",
            {"import_rig": True, "mesh": "MissingMesh"},
            {"rig.json": "{}"},
        )
        failed_rig = core._import_animation_jobs(dict(rig))
        assert_failed_import(failed_rig, rig_dir)

        curve_dir = root / "audio2face"
        curve = write_job(
            curve_dir,
            "audio2face",
            {"import_curves": True, "target": "MissingFace"},
            {"curves.json": "{}"},
        )
        failed_curve = core._import_animation_jobs(dict(curve))
        assert_failed_import(failed_curve, curve_dir)

        gnm_dir = root / "gnm"
        gnm_dir.mkdir()
        (gnm_dir / "request.json").write_text(json.dumps({
            "provider": "gnm_predict",
            "parameters": {"import_to_scene": True, "name": "Head"},
        }), encoding="utf-8")
        (gnm_dir / "gnm_params.npz").write_bytes(b"npz")
        gnm_report = {
            "job_id": "gnm-1",
            "state": "completed",
            "directory": str(gnm_dir),
            "result": {"artifacts": [{"path": "gnm_params.npz"}], "metadata": {}},
        }
        failed_gnm = core._import_gnm_predictions(dict(gnm_report))
        assert_failed_import(failed_gnm, gnm_dir)

        success_calls = []

        def ok_retarget(target, **_kwargs):
            success_calls.append(target)
            return {"target": target}

        install_module("blinder.retarget", retarget=ok_retarget)
        ok_dir = root / "kimodo-ok"
        ok_report = write_job(
            ok_dir,
            "kimodo",
            {"prompt": "walk", "import_motion": True, "target": "Hero"},
            {"generated.bvh": BVH},
        )
        imported = core._import_animation_jobs(dict(ok_report))
        assert imported["state"] == "completed", imported
        assert imported.get("ok") is not False, imported
        assert imported.get("imported_objects") == ["Hero"], imported
        assert "import_error" not in imported, imported
        assert (ok_dir / "scene_import.json").is_file()
        replay = core._import_animation_jobs(dict(ok_report))
        assert replay["imported_objects"] == ["Hero"], replay
        assert success_calls == ["Hero"], success_calls

        class Worker:
            class providers:
                @staticmethod
                def status(job_id):
                    assert job_id == "job-1"
                    return dict(motion)

        install_module("blinder.retarget", retarget=missing_retarget)
        operation = core.Operation(
            "providers.status",
            "status",
            {"job_id": {"type": "string", "minLength": 1}},
            ("job_id",),
            read_only=True,
        )
        invoked = operation.invoke({"job_id": "job-1"}, Worker())
        assert_failed_import(invoked, motion_dir)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def binary_supports_animation_import(binary: str) -> bool:
    candidates = []
    given = Path(binary)
    candidates.append(given.parent / "resources/scripts/modules/blinder")
    resolved = given.resolve()
    if resolved.parent != given.parent:
        candidates.append(resolved.parent / "resources/scripts/modules/blinder")
    for resources in candidates:
        for relative in ("ops_registry/core.py", "production.py"):
            path = resources / relative
            if path.is_file() and "_import_animation_jobs" in path.read_text(encoding="utf-8"):
                return True
    return False


def test_mcp(binary: str) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from agent_e2e_test import McpClient

    if not binary_supports_animation_import(binary):
        print("provider_import_error_test: skipped MCP (binary lacks animation import hooks)")
        return

    root = Path(tempfile.mkdtemp(prefix="blinder_provider_import_mcp_"))
    client = None
    try:
        printed = json.loads(subprocess.check_output([sys.executable, str(ADAPTER), "--print-registry"], text=True))
        spec = printed["providers"]["kimodo"]
        spec["command"] = [sys.executable, str(ADAPTER)]
        spec["timeout_s"] = 30
        spec["hardware"] = "cpu"
        registry_path = root / "providers.json"
        registry_path.write_text(json.dumps({
            "version": 1,
            "cache_dir": str(root / "cache"),
            "providers": {"kimodo": spec},
        }), encoding="utf-8")
        os.environ["BLINDER_PROVIDERS"] = str(registry_path)
        os.environ["BLINDER_KIMODO_STUB"] = "1"
        client = McpClient(binary)
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        doctor = client.tool("blinder_provider_doctor", {"provider": "kimodo"})[0]
        assert doctor.get("ok") is True, doctor
        kimodo = doctor["providers"]["kimodo"]
        assert kimodo.get("stub") is True, kimodo
        assert str(kimodo.get("adapter", "")).endswith("kimodo.py"), kimodo
        started = client.tool("blinder_submit_job", {
            "provider": "kimodo",
            "task": "generate",
            "parameters": {
                "prompt": "A person walks forward.",
                "frames": 4,
                "import_motion": True,
                "target": "MissingRig",
            },
        })[0]
        deadline = time.monotonic() + 30
        status = None
        while time.monotonic() < deadline:
            status = client.tool("blinder_job_status", {"job_id": started["job_id"]})[0]
            if status.get("state") in ("completed", "failed", "cancelled"):
                break
            time.sleep(0.1)
        assert status is not None, "job status never arrived"
        silent_success = (
            status.get("state") == "completed"
            and not status.get("import_error")
            and status.get("ok") is not False
        )
        assert not silent_success, status
        assert status.get("import_error") or status.get("state") == "failed" or status.get("ok") is False, status
        artifacts = ((status.get("result") or {}).get("artifacts")) or []
        assert artifacts, status
    finally:
        if client is not None:
            client.close()
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    test_helpers()
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    if binary:
        test_mcp(binary)
    else:
        print("provider_import_error_test: skipped MCP (no Blinder binary)")
    print("provider_import_error_test: ok")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"provider_import_error_test FAILED: {exc}", file=sys.stderr)
        raise
