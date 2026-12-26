#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check provider isolation, cache integrity, replay, cancellation and recovery over MCP."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

from agent_e2e_test import McpClient

HERE = Path(__file__).resolve().parent
MESH_PARAMS = {"sides": 6, "radius": 0.25, "height": 0.4}
MOTION_PARAMS = {"samples": 5, "degrees": 60, "axis": "Y"}


def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def call_with_progress(client, name, arguments, token):
    client._id += 1
    req = {
        "jsonrpc": "2.0",
        "id": client._id,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments, "_meta": {"progressToken": token}},
    }
    assert client.proc.stdin is not None and client.proc.stdout is not None
    client.proc.stdin.write(json.dumps(req) + "\n")
    client.proc.stdin.flush()
    frames = []
    while True:
        line = client.proc.stdout.readline()
        if not line:
            raise AssertionError("MCP EOF while waiting for progress")
        frame = json.loads(line)
        frames.append(frame)
        if frame.get("id") == client._id:
            return frames


def artifact_identity(result):
    """Cached artifact payload. absolute_path is the current cache location."""
    artifacts = []
    for item in result["artifacts"]:
        artifacts.append({key: value for key, value in item.items() if key != "absolute_path"})
    return {**result, "artifacts": artifacts}


def assert_absolute(report):
    for item in report["result"]["artifacts"]:
        assert item["absolute_path"] == str(Path(report["directory"]) / item["path"]), report
        assert Path(item["absolute_path"]).is_file()


def run(binary, root, *, installed=False):
    kit = (Path(binary).resolve().parent / "agent-kit" if installed
           else HERE.parents[1] / "scripts/blinder_agent_kit")
    providers = kit / "providers"
    example_path = providers / "finish.py"
    mesh_path = providers / "mesh.py"
    motion_path = providers / "motion.py"
    registry = root / "providers.json"
    finish_parameters = {
        "type": "object", "additionalProperties": False,
        "properties": {"material": {"type": "string"}, "color": {
            "type": "array", "items": {"type": "number", "minimum": 0, "maximum": 1},
        }},
        "required": ["material", "color"],
    }
    example = {
        "version": "1.0",
        "tasks": ["finish"],
        "command": [sys.executable, str(example_path)],
        "outputs": ["scene_ir"],
        "deterministic": True,
        "parameters": finish_parameters,
    }
    script_copy = root / "mesh_copy.py"
    script_copy.write_text(mesh_path.read_text(encoding="utf-8"), encoding="utf-8")
    wrapper = root / "mesh-runner.sh"
    wrapper.write_text("#!/bin/sh\nexec \"$1\" \"$2\"\n", encoding="utf-8")
    wrapper.chmod(0o755)
    mesh_spec = {
        "version": "1.0",
        "tasks": ["mesh"],
        "command": [sys.executable, str(mesh_path)],
        "outputs": ["scene_ir"],
        "deterministic": True,
        "parameters": {
            "type": "object", "additionalProperties": False,
            "required": ["sides", "radius", "height"],
            "properties": {
                "sides": {"type": "integer", "minimum": 3, "maximum": 64},
                "radius": {"type": "number", "exclusiveMinimum": 0, "maximum": 10},
                "height": {"type": "number", "exclusiveMinimum": 0, "maximum": 10},
            },
        },
    }
    motion_spec = {
        "version": "1.0",
        "tasks": ["motion"],
        "command": [sys.executable, str(motion_path)],
        "outputs": ["scene_ir"],
        "deterministic": True,
        "parameters": {
            "type": "object", "additionalProperties": False,
            "required": ["samples", "degrees", "axis"],
            "properties": {
                "samples": {"type": "integer", "minimum": 2, "maximum": 120},
                "degrees": {"type": "number", "minimum": -360, "maximum": 360},
                "axis": {"type": "string", "enum": ["X", "Y", "Z"]},
            },
        },
    }
    config = {
        "version": 1, "cache_dir": str(root / "cache"),
        "providers": {
            "local": example,
            "slow": {**example, "command": [sys.executable, "-c", (
                "import time, pathlib; pathlib.Path('progress.json').write_text('{\"fraction\": 0.2}'); time.sleep(30)"
            )]},
            "bad": {**example, "command": [sys.executable, "-c", "raise SystemExit(2)"]},
            "mesh": mesh_spec,
            "motion": motion_spec,
            "mesh_script": {**mesh_spec, "command": [sys.executable, str(script_copy)]},
            "mesh_exec": {**mesh_spec, "command": [str(wrapper), sys.executable, str(mesh_path)]},
        },
    }

    def save_registry():
        registry.write_text(json.dumps(config))

    save_registry()
    os.environ.pop("BLINDER_PROVIDERS", None)
    client = McpClient(binary, "--no-python")

    def reopen():
        nonlocal client
        client.close()
        client = McpClient(binary, "--no-python")
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})

    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})

        def tool(name, **kwargs):
            return client.tool("blinder_" + name, kwargs)[0]

        def raw(name, **kwargs):
            return client.call("tools/call", {"name": "blinder_" + name, "arguments": kwargs})["result"]

        def launch(provider, task="finish", parameters=None, inputs=None):
            if parameters is None and task == "finish":
                parameters = {"material": "Enamel", "color": [0.02, 0.05, 0.5]}
            if inputs is None and task == "finish":
                inputs = [str(HERE / "fixtures/task_lamp.blinder.json")]
            arguments = {"provider": provider, "task": task}
            if parameters is not None:
                arguments["parameters"] = parameters
            if inputs is not None:
                arguments["inputs"] = inputs
            return tool("submit_job", **arguments)["job_id"]

        def finish(job_id):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                data = tool("job_status", job_id=job_id)
                if data["state"] not in ("running", "queued"):
                    return data
                time.sleep(.02)
            raise AssertionError("MCP job never completed")

        def artifact_sha(report):
            item = report["result"]["artifacts"][0]
            path = Path(report["directory"]) / item["path"]
            digest = file_sha(path)
            assert digest == item["sha256"], report
            return digest, path.read_bytes()

        listed = {t["name"] for t in client.call("tools/list")["result"]["tools"]}
        assert "blinder_run_python" not in listed
        assert "blinder_provider_doctor" in listed
        discovered = tool("providers")["providers"]
        assert "kimodo" in discovered and "command" not in discovered["kimodo"]
        doctor = tool("provider_doctor")
        assert doctor["ok"] is True and "kimodo" in doctor["providers"], doctor
        kimodo = doctor["providers"]["kimodo"]
        assert kimodo["adapter"] and kimodo["adapter"].endswith("kimodo.py"), kimodo
        assert "install_error" in kimodo and "gpu_lease" in doctor, doctor
        os.environ["BLINDER_PROVIDERS"] = str(registry)
        reopen()
        catalog = tool("providers")["providers"]
        assert {
            "local", "slow", "bad", "mesh", "motion", "mesh_script", "mesh_exec",
        } <= set(catalog) and "command" not in catalog["local"]
        assert catalog["mesh"]["tasks"] == ["mesh"] and catalog["motion"]["tasks"] == ["motion"]
        invalid = client.call("tools/call", {"name": "blinder_submit_job", "arguments": {
            "provider": "local", "task": "finish", "parameters": {"material": "Enamel", "color": [-1, 0, 0]},
        }})["result"]
        assert invalid["isError"] and "minimum" in invalid["content"][0]["text"]
        slow = launch("slow")
        job = launch("local")
        result = finish(job)
        assert result["state"] == "completed" and not result["cached"], result
        deadline = time.monotonic() + 5
        while tool("job_status", job_id=slow).get("fraction") != .2:
            assert time.monotonic() < deadline
            time.sleep(.02)
        progress_frames = call_with_progress(client, "blinder_job_status", {"job_id": slow}, "tok-provider")
        progress = [frame for frame in progress_frames if frame.get("method") == "notifications/progress"]
        assert progress, progress_frames
        assert {frame["params"]["progressToken"] for frame in progress} == {"tok-provider"}
        assert any(frame["params"].get("progress") == .2 for frame in progress), progress
        finished_item = result["result"]["artifacts"][0]
        assert finished_item["absolute_path"] == str(Path(result["directory"]) / finished_item["path"])
        assert Path(finished_item["absolute_path"]).is_file()
        assert tool("job_status", job_id=slow)["state"] == "running"
        deadline = time.monotonic() + 5
        while tool("job_status", job_id=slow).get("fraction") != .2:
            assert time.monotonic() < deadline
            time.sleep(.02)
        tool("cancel_job", job_id=slow)
        assert finish(slow)["state"] == "cancelled"
        assert finish(launch("bad"))["state"] == "failed"
        replay = finish(launch("local"))
        assert replay["cached"] and replay["job_id"] == job
        asset = Path(result["directory"]) / result["result"]["artifacts"][0]["path"]
        spec = json.loads(asset.read_text())
        assert spec["materials"]["Enamel"]["pbr"]["base_color"] == [.02, .05, .5, 1.]
        assert tool("compile_scene", spec=spec, clear=True)["object_count"] == 5

        mesh_job = launch("mesh", "mesh", MESH_PARAMS)
        motion_job = launch("motion", "motion", MOTION_PARAMS)
        mesh = finish(mesh_job)
        motion = finish(motion_job)
        assert mesh["state"] == "completed" and not mesh["cached"], mesh
        assert motion["state"] == "completed" and not motion["cached"], motion
        assert mesh["job_id"] != motion["job_id"]
        mesh_sha, mesh_bytes = artifact_sha(mesh)
        motion_sha, motion_bytes = artifact_sha(motion)
        mesh_again = finish(launch("mesh", "mesh", MESH_PARAMS))
        motion_again = finish(launch("motion", "motion", MOTION_PARAMS))
        assert mesh_again["cached"] and mesh_again["job_id"] == mesh_job
        assert motion_again["cached"] and motion_again["job_id"] == motion_job
        digest_path = Path(mesh["directory"]) / ".digest"
        digest_bytes = digest_path.read_bytes()
        digest_path.unlink()
        incomplete = finish(launch("mesh", "mesh", MESH_PARAMS))
        assert incomplete["state"] == "completed" and not incomplete["cached"], incomplete
        assert artifact_sha(incomplete) == (mesh_sha, mesh_bytes)
        digest_path.write_text("0" * 64, encoding="utf-8")
        rebuilt_digest = finish(launch("mesh", "mesh", MESH_PARAMS))
        assert rebuilt_digest["state"] == "completed" and not rebuilt_digest["cached"], rebuilt_digest
        assert artifact_sha(rebuilt_digest) == (mesh_sha, mesh_bytes)
        cache_root = Path(mesh["directory"]).parent
        stale = cache_root / ("a" * 64)
        stale.mkdir()
        (stale / "request.json").write_text("{}", encoding="utf-8")
        leftover_tmp = cache_root / "tmp-leftover"
        leftover_tmp.mkdir()
        (leftover_tmp / "progress.json").write_text("{}", encoding="utf-8")
        unrelated = cache_root / "notes.txt"
        unrelated.write_text("keep", encoding="utf-8")
        live_slow = launch("slow")
        deadline = time.monotonic() + 5
        live_tmp = []
        while time.monotonic() < deadline:
            live_tmp = [path for path in cache_root.iterdir() if path.is_dir() and path.name.startswith("tmp") and path != leftover_tmp]
            if live_tmp and tool("job_status", job_id=live_slow)["state"] == "running":
                break
            time.sleep(.02)
        assert live_tmp, "running job did not create a tmp work directory"
        swept = tool("provider_doctor", gc=True)
        removed = set(swept.get("gc", {}).get("removed", []))
        assert str(stale) in removed, swept
        assert str(leftover_tmp) in removed, swept
        assert leftover_tmp.exists() is False
        for path in live_tmp:
            assert path.is_dir(), path
            assert str(path) not in removed, swept
        assert tool("job_status", job_id=live_slow)["state"] == "running"
        tool("cancel_job", job_id=live_slow)
        assert finish(live_slow)["state"] == "cancelled"
        assert unrelated.is_file() and unrelated.read_text(encoding="utf-8") == "keep"
        assert digest_path.is_file()
        assert artifact_sha(mesh_again) == (mesh_sha, mesh_bytes)
        assert artifact_sha(motion_again) == (motion_sha, motion_bytes)
        other = finish(launch("mesh", "mesh", {**MESH_PARAMS, "sides": 4}))
        assert other["job_id"] != mesh_job and not other["cached"]
        mesh_scene = json.loads(mesh_bytes)
        motion_scene = json.loads(motion_bytes)
        assert mesh_scene["name"] == "ProceduralMesh"
        assert len(mesh_scene["objects"][0]["verts"]) == 14
        assert len(mesh_scene["objects"][0]["faces"]) == 18
        assert motion_scene["name"] == "ProceduralMotion"
        assert motion_scene["animation"][0]["keyframes"][-1]["rotation_degrees"] == [0.0, 60.0, 0.0]
        assert tool("compile_scene", spec=mesh_scene, clear=True)["object_count"] == 1
        assert tool("compile_scene", spec=motion_scene, clear=True)["object_count"] == 2
        # Transfer a third-party take onto a different pivot and sync the
        # switch to the new motion without importing its placeholder geometry.
        tool("compile_scene", spec=spec, clear=True)
        event = {"game:event": {"time_seconds": .125, "action": "switch"}}
        revision = {"tracks": {"Hinge": {"keyframes": motion_scene["animation"][0]["keyframes"]}},
                    "components": {"lamp": event}}
        preview = tool("revise_motion", preview=True, **revision)
        assert preview["objects"] == ["BulbSocket", "Hinge", "Shade"]
        assert preview["runtime_ids"] == ["lamp"]
        assert raw("revise_motion", **revision)["isError"]
        applied = tool("revise_motion", expected_revision=preview["before"], **revision)
        assert applied["revision"] == preview["revision"]
        assert raw("revise_motion", expected_revision=preview["before"], **revision)["isError"]
        assert not tool("revise_motion", preview=True, **revision)["tracks"]
        scene_file = root / "revised.blinder.json"
        tool("save_scene", filepath=str(scene_file))
        saved = json.loads(scene_file.read_text())
        assert saved["runtime"]["scene"]["components"] == event
        assert saved["animation"][0]["keyframes"] == motion_scene["animation"][0]["keyframes"]
        assert saved["animation"][0]["frame_end"] == 25
        package = root / "revised"
        tool("publish_asset", profile="gltf_game", required=["animation"], output_dir=str(package))
        verification = tool("verify_runtime", filepath=str(package / "asset.glb"))
        assert verification["ok"] and verification["metadata"]["scene"]["components"] == event
        mesh_provenance = {item["index"]: item["sha256"] for item in mesh["provenance"]}
        assert mesh_provenance == {0: file_sha(sys.executable), 1: file_sha(mesh_path)}

        script_job = launch("mesh_script", "mesh", MESH_PARAMS)
        script_result = finish(script_job)
        assert script_result["state"] == "completed" and not script_result["cached"]
        script_dir = Path(script_result["directory"])
        script_sha, script_bytes = artifact_sha(script_result)
        assert script_sha == mesh_sha and script_bytes == mesh_bytes
        exec_job = launch("mesh_exec", "mesh", MESH_PARAMS)
        exec_result = finish(exec_job)
        assert exec_result["state"] == "completed" and not exec_result["cached"]
        exec_sha, _exec_bytes = artifact_sha(exec_result)
        assert exec_sha == mesh_sha
        exec_provenance = {item["index"]: item["sha256"] for item in exec_result["provenance"]}
        assert exec_provenance == {
            0: file_sha(wrapper),
            1: file_sha(sys.executable),
            2: file_sha(mesh_path),
        }

        reopen()
        assert finish(job)["result"] == result["result"]
        assert finish(mesh_job)["cached"] and artifact_sha(finish(mesh_job))[0] == mesh_sha
        assert finish(motion_job)["cached"] and artifact_sha(finish(motion_job))[0] == motion_sha
        config["providers"]["recorded"] = {
            **example,
            "command": [sys.executable, str(providers / "replay.py"), result["directory"]],
        }
        save_registry()
        reopen()
        assert finish(job)["result"] == result["result"]
        recorded = finish(launch("recorded"))
        assert artifact_identity(recorded["result"]) == artifact_identity(result["result"])
        assert recorded["job_id"] != job
        assert_absolute(recorded)

        moved = root / "cache-moved"
        shutil.move(root / "cache", moved)
        config["cache_dir"] = str(moved)
        finish_dir = moved / Path(result["directory"]).name
        script_dir = moved / script_dir.name
        config["providers"]["recorded"]["command"] = [
            sys.executable, str(providers / "replay.py"), str(finish_dir),
        ]
        save_registry()
        reopen()
        moved_finish = finish(job)
        moved_mesh = finish(mesh_job)
        moved_motion = finish(motion_job)
        assert moved_finish["cached"] and artifact_identity(moved_finish["result"]) == artifact_identity(result["result"])
        assert_absolute(moved_finish)
        assert moved_mesh["cached"] and artifact_sha(moved_mesh) == (mesh_sha, mesh_bytes)
        assert moved_motion["cached"] and artifact_sha(moved_motion) == (motion_sha, motion_bytes)
        assert Path(moved_mesh["directory"]).resolve().is_relative_to(moved.resolve())
        moved_recorded = finish(launch("recorded"))
        assert artifact_identity(moved_recorded["result"]) == artifact_identity(result["result"])
        assert moved_recorded["job_id"] != job
        assert_absolute(moved_recorded)

        config["cache_dir"] = str(root / "cache-clean")
        save_registry()
        reopen()
        clean_mesh = finish(launch("mesh", "mesh", MESH_PARAMS))
        clean_motion = finish(launch("motion", "motion", MOTION_PARAMS))
        assert clean_mesh["job_id"] == mesh_job and not clean_mesh["cached"]
        assert clean_motion["job_id"] == motion_job and not clean_motion["cached"]
        assert artifact_sha(clean_mesh) == (mesh_sha, mesh_bytes)
        assert artifact_sha(clean_motion) == (motion_sha, motion_bytes)

        script_copy.write_text("raise SystemExit(3)\n", encoding="utf-8")
        wrapper.write_text("#!/bin/sh\n# rebuilt\nexec \"$1\" \"$2\"\n", encoding="utf-8")
        config["cache_dir"] = str(moved)
        save_registry()
        reopen()
        stale_script = raw("job_status", job_id=script_job)
        stale_exec = raw("job_status", job_id=exec_job)
        assert stale_script["isError"] and "changed" in stale_script["content"][0]["text"]
        assert stale_exec["isError"] and "changed" in stale_exec["content"][0]["text"]
        assert (script_dir / "mesh.blinder.json").read_bytes() == script_bytes
        failed = finish(launch("mesh_script", "mesh", MESH_PARAMS))
        assert failed["state"] == "failed" and failed["job_id"] != script_job
        assert (script_dir / "mesh.blinder.json").read_bytes() == script_bytes
        rebuilt = finish(launch("mesh_exec", "mesh", MESH_PARAMS))
        assert rebuilt["state"] == "completed" and not rebuilt["cached"]
        assert rebuilt["job_id"] != exec_job
        assert artifact_sha(rebuilt)[0] == exec_sha
        assert {item["index"]: item["sha256"] for item in rebuilt["provenance"]}[0] == file_sha(wrapper)

        asset = finish_dir / Path(asset.name)
        asset.write_text("damaged")
        repaired = finish(launch("local"))
        assert repaired["state"] == "completed" and not repaired["cached"], repaired
        repaired_spec = json.loads((Path(repaired["directory"]) / repaired["result"]["artifacts"][0]["path"]).read_text())
        assert repaired_spec["materials"]["Enamel"]["pbr"]["base_color"] == [.02, .05, .5, 1.]
    finally:
        client.close()


def _modules_dir(binary: str) -> Path:
    """Prefer the kit that shipped with the binary. Clean-host checks out tests only."""
    binary_dir = Path(binary).resolve().parent
    candidates = (
        binary_dir / "resources" / "scripts" / "modules",
        binary_dir.parent / "resources" / "scripts" / "modules",
        HERE.parents[1] / "scripts" / "modules",
    )
    for candidate in candidates:
        if (candidate / "blinder" / "providers.py").is_file():
            return candidate
    raise AssertionError(f"blinder.providers not found beside {binary}")


def test_motion_alias_endpoints(binary: str):
    """Per-alias env vars override the shared HTTP motion endpoint."""
    modules = _modules_dir(binary)
    code = r"""
import os, sys, types, hashlib
from pathlib import Path
modules = Path(sys.argv[1])
sys.path.insert(0, str(modules))
blinder = types.ModuleType("blinder")
blinder.__path__ = [str(modules / "blinder")]
blinder.__package__ = "blinder"
sys.modules["blinder"] = blinder
export = types.ModuleType("blinder.export")
export.__package__ = "blinder"
def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        digest.update(handle.read())
    return digest.hexdigest()
export._sha256_file = _sha256_file
sys.modules["blinder.export"] = export
from blinder.providers import _motion_endpoint
os.environ["BLINDER_MOTION_ENDPOINT"] = "http://shared.example/motion"
os.environ["BLINDER_MOMASK_ENDPOINT"] = "http://momask.example/motion"
assert _motion_endpoint("momask", None) == "http://momask.example/motion"
assert _motion_endpoint("mdm", None) == "http://shared.example/motion"
assert _motion_endpoint("mdm", "http://explicit.example/motion") == "http://explicit.example/motion"
print("motion-alias-ok")
"""
    completed = __import__("subprocess").run(
        [sys.executable, "-c", code, str(modules)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    assert "motion-alias-ok" in completed.stdout


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--installed", action="store_true", help="Only use providers shipped in the relocated kit")
    args = parser.parse_args()
    test_motion_alias_endpoints(args.binary)
    with tempfile.TemporaryDirectory() as tmp:
        run(args.binary, Path(tmp), installed=args.installed)
