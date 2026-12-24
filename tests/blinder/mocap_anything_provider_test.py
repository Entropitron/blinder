#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Offline MoCapAnything provider checks. No GPU or weights.

Host Python without NumPy re-enters Blinder for BVH and pose ingest.

Usage:
    python3 tests/blinder/mocap_anything_provider_test.py
    python3 tests/blinder/mocap_anything_provider_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import types
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ADAPTER = REPO / "scripts/blinder_agent_kit/providers/mocap_anything.py"

ENV_KEYS = (
    "BLINDER_MOCAP_ANYTHING_URL",
    "BLINDER_MOCAP_ANYTHING_CMD",
    "BLINDER_MOCAP_ANYTHING_DIR",
    "BLINDER_MOCAP_ANYTHING_PYTHON",
    "BLINDER_MOCAP_ANYTHING_STUB",
    "BLINDER_MOCAP_ANYTHING_CONFIG",
)

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
)


def run_adapter(args: list[str], cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    merged = os.environ.copy()
    for key in ENV_KEYS:
        merged.pop(key, None)
    if env:
        merged.update(env)
    return subprocess.run(
        [sys.executable, str(ADAPTER), *args],
        cwd=cwd,
        env=merged,
        text=True,
        capture_output=True,
        check=False,
    )


def write_request(cwd: Path, task: str, inputs: list[Path], parameters: dict | None = None) -> None:
    payload = {
        "version": 1,
        "provider": "mocap_anything",
        "provider_version": "1.0.0",
        "task": task,
        "parameters": parameters or {},
        "inputs": [{"path": str(path), "sha256": "0" * 64} for path in inputs],
    }
    (cwd / "request.json").write_text(json.dumps(payload), encoding="utf-8")


def load_module(name: str, relative: str):
    modules = REPO / "scripts" / "modules"
    sys.path.insert(0, str(modules))
    if "blinder" not in sys.modules:
        package = types.ModuleType("blinder")
        package.__path__ = [str(modules / "blinder")]
        package.__package__ = "blinder"
        sys.modules["blinder"] = package
    if name.startswith("blinder.autorig") and "blinder.autorig" not in sys.modules:
        autorig = types.ModuleType("blinder.autorig")
        autorig.__path__ = [str(modules / "blinder" / "autorig")]
        autorig.__package__ = "blinder.autorig"
        sys.modules["blinder.autorig"] = autorig
    import importlib

    return importlib.import_module(name)


def test_direct() -> None:
    root = Path(tempfile.mkdtemp(prefix="blinder_mocap_anything_"))
    try:
        printed = run_adapter(["--print-registry"], root)
        assert printed.returncode == 0, printed.stderr
        document = json.loads(printed.stdout)
        spec = document["providers"]["mocap_anything"]
        assert spec["tasks"] == ["video_to_motion", "image_pose"]
        assert spec["outputs"] == ["motion"]
        assert spec["parameters"]["properties"]["backend"]["enum"] == ["mocap_anything", "gvhmr", "sam3d"]

        video = root / "clip.mp4"
        video.write_bytes(b"stub-video")
        dog = root / "dog_run.mp4"
        dog.write_bytes(b"stub-dog")
        image = root / "pose.png"
        image.write_bytes(PNG)

        missing = root / "missing"
        missing.mkdir()
        write_request(missing, "video_to_motion", [video])
        absent = run_adapter([], missing)
        assert absent.returncode != 0
        message = json.loads((missing / "error.json").read_text(encoding="utf-8"))["error"]
        assert "MOCAP_ANYTHING.md" in message
        assert "BLINDER_MOCAP_ANYTHING_URL" in message
        assert "BLINDER_MOCAP_ANYTHING_CMD" in message
        assert "BLINDER_MOCAP_ANYTHING_DIR" in message

        biped = root / "biped"
        biped.mkdir()
        write_request(biped, "video_to_motion", [video], {"fps": 24, "backend": "gvhmr"})
        ran = run_adapter([], biped, {"BLINDER_MOCAP_ANYTHING_STUB": "1"})
        assert ran.returncode == 0, ran.stderr
        bvh = (biped / "generated.bvh").read_text(encoding="utf-8")
        assert "ROOT Hips" in bvh
        assert "JOINT LeftFoot" in bvh
        assert "FrontLeftPaw" not in bvh
        result = json.loads((biped / "result.json").read_text(encoding="utf-8"))
        assert result["metadata"]["adapter"] == "mocap_anything"
        assert result["metadata"]["skeleton"] == "biped"

        quad = root / "quad"
        quad.mkdir()
        write_request(quad, "video_to_motion", [dog])
        quad_run = run_adapter([], quad, {"BLINDER_MOCAP_ANYTHING_STUB": "1"})
        assert quad_run.returncode == 0, quad_run.stderr
        quad_bvh = (quad / "generated.bvh").read_text(encoding="utf-8")
        assert "FrontLeftPaw" in quad_bvh
        quad_result = json.loads((quad / "result.json").read_text(encoding="utf-8"))
        assert quad_result["metadata"]["skeleton"] == "quadruped"

        pose_job = root / "image"
        pose_job.mkdir()
        write_request(pose_job, "image_pose", [image])
        pose_run = run_adapter([], pose_job, {"BLINDER_MOCAP_ANYTHING_STUB": "1"})
        assert pose_run.returncode == 0, pose_run.stderr
        pose = json.loads((pose_job / "pose.json").read_text(encoding="utf-8"))
        assert pose["up"] == "z"
        assert pose["fps"] == 1
        assert "keypoints" in pose
        assert len(pose["joints"]["Hips"]) == 2
        pose_result = json.loads((pose_job / "result.json").read_text(encoding="utf-8"))
        assert pose_result["artifacts"][0]["path"] == "pose.json"
        progress = json.loads((pose_job / "progress.json").read_text(encoding="utf-8"))
        assert progress["fraction"] == 1.0

        return biped, pose_job, image
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise


def test_ingest(biped: Path, pose_job: Path, image: Path) -> None:
    video_motion = load_module("blinder.video_motion", "video_motion.py")
    track = video_motion.bvh_to_track(biped / "generated.bvh")
    assert track["fps"] > 0
    assert "Hips" in track["joints"]
    assert track["joints"]["Hips"].shape[0] >= 2
    assert track["joints"]["Hips"].shape[1] == 3
    loaded = video_motion._load(str(biped / "generated.bvh"), "mocap_anything")
    assert "LeftFoot" in loaded["joints"]
    json_track = video_motion._load(str(pose_job / "pose.json"), "sam3d")
    assert json_track["joints"]["Hips"].shape[0] == 2

    pose_api = load_module("blinder.autorig.pose", "pose.py")
    previous = os.environ.get("BLINDER_POSE_ESTIMATOR")
    os.environ["BLINDER_POSE_ESTIMATOR"] = str(pose_job / "pose.json")
    try:
        solved = pose_api.prepare_from_image({"rig": "LimbRig", "image": str(image)})
        assert solved["bones"]
    finally:
        if previous is None:
            os.environ.pop("BLINDER_POSE_ESTIMATOR", None)
        else:
            os.environ["BLINDER_POSE_ESTIMATOR"] = previous
    os.environ.pop("BLINDER_POSE_ESTIMATOR", None)
    try:
        pose_api.prepare_from_image({"rig": "LimbRig", "image": str(image)})
    except pose_api.PoseError as exc:
        assert exc.code == "ESTIMATOR_MISSING"
        assert "mocap_anything" in str(exc)
    else:
        raise AssertionError("missing estimator was accepted")


def _have_numpy() -> bool:
    try:
        import numpy  # noqa: F401
    except ModuleNotFoundError:
        return False
    return True


def _run_ingest_under_blinder(binary: str, biped: Path, pose_job: Path, image: Path) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_mocap_anything_host_")
    script_path = os.path.join(tmp, "script.py")
    test_path = str(Path(__file__).resolve())
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(f"""
                import runpy
                import sys
                sys.argv = [
                    {test_path!r},
                    {binary!r},
                    "--ingest",
                    {str(biped)!r},
                    {str(pose_job)!r},
                    {str(image)!r},
                ]
                runpy.run_path(sys.argv[0], run_name="__main__")
            """).lstrip("\n"))
        proc = subprocess.run(
            [binary, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if proc.returncode != 0 or "mocap_anything_ingest:" not in proc.stdout:
            raise AssertionError(
                f"Blinder ingest re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    if len(sys.argv) > 2 and sys.argv[2] == "--ingest":
        test_ingest(Path(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5]))
        print("mocap_anything_ingest: BVH and pose ingest passed")
        return 0
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    biped, pose_job, image = test_direct()
    root = biped.parent
    try:
        if _have_numpy():
            test_ingest(biped, pose_job, image)
        elif binary:
            _run_ingest_under_blinder(binary, biped, pose_job, image)
        else:
            print("mocap_anything_provider_test needs numpy or a Blinder binary", file=sys.stderr)
            return 1
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print("mocap_anything_provider_test: stub BVH, image pose, BVH ingest, and registry passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"mocap_anything_provider_test FAILED: {exc}", file=sys.stderr)
        raise
