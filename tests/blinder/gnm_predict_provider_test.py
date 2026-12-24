#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""GNM prediction provider in stub mode, plus scene import on job status.

The adapter does not import google-gnm and does not download weights.
The shape archive is a synthetic .npz written by this test.

Usage:
    python3 tests/blinder/gnm_predict_provider_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

try:
    import numpy as np
except ModuleNotFoundError:
    np = None

from agent_e2e_test import McpClient

REPO = Path(__file__).resolve().parents[2]
ADAPTER = REPO / "scripts/blinder_agent_kit/providers/gnm_predict.py"


def write_head(path: Path) -> None:
    template = np.array(
        [
            [0.0, 0.2, 0.1],
            [0.05, 0.2, 0.1],
            [0.05, 0.2, 0.15],
            [0.0, 0.2, 0.15],
            [0.0, 0.0, 0.0],
            [0.05, 0.0, 0.0],
            [0.05, 0.05, 0.0],
            [0.0, 0.05, 0.0],
        ],
        dtype=np.float64,
    )
    identity = np.zeros((1, 8, 3), dtype=np.float64)
    identity[0, 0, 0] = 0.01
    expression = np.zeros((1, 8, 3), dtype=np.float64)
    expression[0, 0, 1] = 0.05
    weights = np.zeros((2, 8), dtype=np.float64)
    weights[1, :4] = 1.0
    weights[0, 4:] = 1.0
    groups = np.zeros((2, 8), dtype=np.float64)
    groups[0, :4] = 1.0
    groups[1, 4:] = 1.0
    corner = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], dtype=np.float64)
    np.savez(
        path,
        version=np.array("4.0"),
        variant=np.array("head"),
        template_vertex_positions=template,
        template_joint_positions=np.array([[0.0, 0.0, 0.0], [0.0, 0.2, 0.0]]),
        vertex_identity_basis=identity,
        joint_identity_basis=np.zeros((1, 2, 3)),
        expression_basis=expression,
        skinning_weights=weights,
        joint_parent_indices=np.array([0, 0], dtype=np.int32),
        quads=np.array([[0, 1, 2, 3], [4, 5, 6, 7]], dtype=np.int32),
        quad_uvs=np.stack([corner, corner]),
        joint_names=np.array(["neck", "head"]),
        expression_names=np.array(["smile"]),
        vertex_group_names=np.array(["skin", "left_eye_interior"]),
        vertex_groups=groups,
        pose_correctives_regressor=np.zeros((18, 24), dtype=np.float64),
    )


def write_png(path: Path) -> None:
    # 1x1 PNG. The stub does not decode the image.
    path.write_bytes(
        bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
            "0000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
        )
    )


def print_registry(env: dict[str, str] | None = None, args: list[str] | None = None) -> dict:
    merged = os.environ.copy()
    merged.pop("BLINDER_GNM_PREDICT_STUB", None)
    if env:
        merged.update(env)
    printed = subprocess.check_output(
        [sys.executable, str(ADAPTER), *(args or []), "--print-registry"],
        text=True,
        env=merged,
    )
    return json.loads(printed)


def test_registry() -> None:
    spec = print_registry()["providers"]["gnm_predict"]
    assert spec["hardware"] == "cuda"
    stub_spec = print_registry({"BLINDER_GNM_PREDICT_STUB": "1"})["providers"]["gnm_predict"]
    assert stub_spec["hardware"] == "cpu"
    root = Path(tempfile.mkdtemp(prefix="blinder_gnm_predict_registry_"))
    try:
        config = root / "gnm_predict.json"
        config.write_text(json.dumps({"stub": True, "device": "cpu"}), encoding="utf-8")
        config_spec = print_registry(args=["--config", str(config)])["providers"]["gnm_predict"]
        assert config_spec["hardware"] == "cpu"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def provider_spec(command: list[str], *, timeout_s: int = 30) -> dict:
    spec = print_registry()["providers"]["gnm_predict"]
    spec["command"] = command
    spec["timeout_s"] = timeout_s
    return spec


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_gnm_predict_host_")
    script_path = os.path.join(tmp, "script.py")
    test_path = str(Path(__file__).resolve())
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(f"""
                import runpy
                import sys
                sys.argv = [{test_path!r}, {binary!r}]
                sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})
                runpy.run_path(sys.argv[0], run_name="__main__")
            """).lstrip("\n"))
        proc = subprocess.run([binary, "--python", script_path], capture_output=True, text=True, timeout=180)
        if proc.returncode != 0:
            raise AssertionError(
                f"Blender re-entry failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        if "gnm_predict_provider_test:" not in proc.stdout:
            raise AssertionError(f"Blender re-entry did not finish.\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        sys.stdout.write(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_mcp(binary: str) -> None:
    root = Path(tempfile.mkdtemp(prefix="blinder_gnm_predict_"))
    model_dir = root / "shape"
    model_dir.mkdir()
    model_path = model_dir / "synthetic_head.npz"
    write_head(model_path)
    image = root / "portrait.png"
    write_png(image)
    video = root / "clip.mp4"
    video.write_bytes(b"stub-video")
    config = root / "gnm_predict.json"
    config.write_text(json.dumps({"stub": True, "device": "cpu", "version": "4.0", "variant": "head"}), encoding="utf-8")
    command = [sys.executable, str(ADAPTER), "--config", str(config)]
    registry = {
        "version": 1,
        "cache_dir": str(root / "cache"),
        "providers": {
            "gnm_predict": {**provider_spec(command), "hardware": "cuda"},
            "gnm_missing": {
                **provider_spec([sys.executable, str(ADAPTER)], timeout_s=20),
                "hardware": "cpu",
            },
        },
    }
    registry_path = root / "providers.json"
    registry_path.write_text(json.dumps(registry), encoding="utf-8")
    os.environ["BLINDER_PROVIDERS"] = str(registry_path)
    os.environ["BLINDER_GNM_MODEL"] = str(model_path)
    os.environ["BLINDER_GNM_PREDICT_STUB_DELAY"] = "0.12"
    # The missing-install provider must not inherit stub mode from the environment.
    os.environ.pop("BLINDER_GNM_PREDICT_STUB", None)

    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})

        def tool(name, arguments=None):
            return client.tool("blinder_" + name, arguments or {})[0]

        def finish(job_id, timeout=30):
            deadline = time.monotonic() + timeout
            last = None
            saw_progress = False
            while time.monotonic() < deadline:
                last = tool("job_status", {"job_id": job_id})
                if last.get("fraction") is not None or last.get("stage"):
                    saw_progress = True
                if last["state"] not in ("running", "queued"):
                    last["_saw_progress"] = saw_progress
                    return last
                time.sleep(0.02)
            raise AssertionError(f"job {job_id} did not finish: {last}")

        catalog = tool("providers")["providers"]
        assert "gnm_predict" in catalog and "command" not in catalog["gnm_predict"]
        assert catalog["gnm_predict"]["tasks"] == [
            "fit_image",
            "fit_images",
            "fit_video",
            "predict_landmarks",
        ]
        assert catalog["gnm_predict"]["hardware"] == "cuda"

        rejected = client.call("tools/call", {"name": "blinder_submit_job", "arguments": {
            "provider": "gnm_predict",
            "task": "fit_image",
            "parameters": {"landmark_preset": "not_a_model"},
            "inputs": [str(image)],
        }})["result"]
        assert rejected["isError"] and "not_a_model" in rejected["content"][0]["text"]

        started = tool("gnm_fit", {
            "task": "fit_image",
            "inputs": [str(image)],
            "parameters": {"name": "PhotoHead", "import_to_scene": True, "create_cameras": True},
        })
        # A second CUDA job waits for the lease while the first stub is still running.
        queued = tool("submit_job", {
            "provider": "gnm_predict",
            "task": "fit_image",
            "parameters": {"name": "QueuedHead", "import_to_scene": False},
            "inputs": [str(image)],
        })
        saw_wait = queued["state"] in ("queued", "running") or queued.get("lease") in ("gpu", None)
        image_done = finish(started["job_id"])
        assert image_done["state"] == "completed", image_done
        assert image_done.get("_saw_progress"), image_done
        # Progress can finish between polls. The completed artifacts still have to exist.
        artifacts = {item["type"]: item for item in image_done["result"]["artifacts"]}
        assert "gnm_params" in artifacts and "fit_summary" in artifacts
        assert Path(artifacts["gnm_params"]["absolute_path"]).is_file()
        imported = image_done.get("imported_objects") or []
        assert "PhotoHead" in imported, image_done
        assert any(name.startswith("PhotoHeadCamera") for name in imported), imported
        again = tool("job_status", {"job_id": started["job_id"]})
        assert again.get("imported_objects") == imported
        queued_done = finish(queued["job_id"])
        assert queued_done["state"] == "completed", queued_done
        assert "imported_objects" not in queued_done
        assert saw_wait

        scene = client.tool("blinder_run_python", {"code": textwrap.dedent("""
            import blinder
            head = blinder.data.objects.get("PhotoHead")
            camera = blinder.data.objects.get("PhotoHeadCamera")
            copies = [obj.name for obj in blinder.data.objects if obj.name.startswith("PhotoHead")]
            result = {
                "head": head.name if head else "",
                "verts": len(head.data.vertices) if head else 0,
                "camera": camera.name if camera else "",
                "lens": float(camera.data.lens) if camera else 0.0,
                "copies": copies,
                "smile": float(head.data.shape_keys.key_blocks["smile"].value) if head and head.data.shape_keys else None,
            }
        """)})[0]
        assert scene["ok"], scene
        assert scene["result"]["verts"] == 8, scene
        assert scene["result"]["camera"] == "PhotoHeadCamera", scene
        assert scene["result"]["lens"] > 0.0, scene
        assert scene["result"]["copies"].count("PhotoHead") == 1, scene

        video_job = tool("submit_job", {
            "provider": "gnm_predict",
            "task": "fit_video",
            "parameters": {"name": "VideoHead", "fps": 24, "import_to_scene": True},
            "inputs": [str(video)],
        })
        video_done = finish(video_job["job_id"])
        assert video_done["state"] == "completed", video_done
        assert "VideoHead" in (video_done.get("imported_objects") or []), video_done
        motion = client.tool("blinder_run_python", {"code": textwrap.dedent("""
            import blinder
            scene = blinder.context.scene
            head = blinder.data.objects["VideoHead"]
            arm = blinder.data.objects[head.parent.name]
            scene.frame_set(1)
            smile_1 = float(head.data.shape_keys.key_blocks["smile"].value)
            bone_1 = [float(v) for v in arm.pose.bones["head"].rotation_quaternion]
            loc_1 = [float(v) for v in arm.location]
            scene.frame_set(3)
            smile_3 = float(head.data.shape_keys.key_blocks["smile"].value)
            bone_3 = [float(v) for v in arm.pose.bones["head"].rotation_quaternion]
            loc_3 = [float(v) for v in arm.location]
            exported = []
            for label, path in (("glb", "/tmp/gnm_predict_video.glb"), ("usd", "/tmp/gnm_predict_video.usdc")):
                try:
                    if label == "glb":
                        blinder.ops.export_scene.gltf(filepath=path, export_format="GLB")
                    else:
                        blinder.ops.wm.usd_export(filepath=path)
                    exported.append(label)
                except Exception as exc:
                    exported.append(label + ":" + type(exc).__name__)
            result = {
                "smile_1": smile_1,
                "smile_3": smile_3,
                "bone_1": bone_1,
                "bone_3": bone_3,
                "loc_1": loc_1,
                "loc_3": loc_3,
                "frames": int(scene.frame_end),
                "exported": exported,
            }
        """)})[0]
        assert motion["ok"], motion
        body = motion["result"]
        assert body["frames"] == 3, body
        assert body["smile_3"] != body["smile_1"], body
        assert body["bone_3"] != body["bone_1"] or body["loc_3"] != body["loc_1"], body
        assert any(item in ("glb", "usd") for item in body["exported"]), body

        missing = tool("submit_job", {
            "provider": "gnm_missing",
            "task": "fit_image",
            "parameters": {"import_to_scene": False},
            "inputs": [str(image)],
        })
        failed = finish(missing["job_id"])
        assert failed["state"] == "failed", failed
        assert "GNM_PREDICT.md" in failed.get("error", ""), failed
        print(
            "gnm_predict_provider_test: "
            f"image={imported} smile={body['smile_1']}->{body['smile_3']} export={body['exported']}"
        )
    finally:
        client.close()
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    test_registry()
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    if not binary:
        print("gnm_predict_provider_test needs a Blinder binary", file=sys.stderr)
        return 1
    if np is None:
        _run_under_blinder(binary)
        return 0
    test_mcp(binary)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"gnm_predict_provider_test FAILED: {exc}", file=sys.stderr)
        raise
