#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Clean-host proof that missing GNM weights and neural backends fail closed.

The relocated install is the only product tree. GNM weight variables stay
unset. Neural adapters run from the agent kit beside the binary with stub
mode off and backend variables unset. This test does not download weights.
A development ``install_agent`` binary has no adjacent ``agent-kit``, so the
full suite skips this check. ``verify_install.py`` runs it against the
relocated package.

    python3 tests/blinder/clean_host_gnm_neural_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from agent_e2e_test import McpClient

_WEIGHT_NAMES = (
    "gnm_head.npz",
    "gnm_openxr_head.npz",
    "gnm_body.npz",
    "identity_decoder_model.npz",
    "expression_decoder_model.npz",
)
_GNM_ENV = (
    "BLINDER_GNM_DIR",
    "BLINDER_GNM_MODEL",
)
_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf"
    b"\xc0\x00\x00\x00\x03\x00\x01\x00\x05\xfe\xd4\xef\x00\x00\x00\x00IEND\xaeB`\x82"
)
_OBJ = "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\n"

# Neural adapters shipped in the agent kit. Each fails closed when stub is
# off and no backend URL, command, directory, or config is set.
_PROVIDERS = (
    {
        "name": "kimodo",
        "script": "kimodo.py",
        "task": "generate",
        "parameters": {"prompt": "A person walks forward."},
        "inputs": (),
        "env": (
            "BLINDER_KIMODO_URL",
            "BLINDER_KIMODO_CMD",
            "BLINDER_KIMODO_DIR",
            "BLINDER_KIMODO_PYTHON",
            "BLINDER_KIMODO_STUB",
            "BLINDER_KIMODO_CONFIG",
        ),
        "needles": (
            "Kimodo is not configured for Blinder.",
            "BLINDER_KIMODO_URL",
            "BLINDER_KIMODO_CMD",
            "BLINDER_KIMODO_DIR",
            "BLINDER_KIMODO_STUB",
            "Blinder does not download Kimodo",
            "KIMODO.md",
        ),
    },
    {
        "name": "unimate",
        "script": "unimate.py",
        "task": "generate",
        "parameters": {"prompt": "An object walks forward."},
        "inputs": (),
        "env": (
            "BLINDER_UNIMATE_URL",
            "BLINDER_UNIMATE_CMD",
            "BLINDER_UNIMATE_DIR",
            "BLINDER_UNIMATE_PYTHON",
            "BLINDER_UNIMATE_STUB",
            "BLINDER_UNIMATE_CONFIG",
        ),
        "needles": (
            "UniMate is not configured for Blinder.",
            "BLINDER_UNIMATE_URL",
            "BLINDER_UNIMATE_CMD",
            "BLINDER_UNIMATE_DIR",
            "BLINDER_UNIMATE_STUB",
            "Blinder does not download UniMate",
            "UNIMATE.md",
        ),
    },
    {
        "name": "skintokens",
        "script": "skintokens.py",
        "task": "autorig",
        "parameters": {},
        "inputs": ("mesh.obj",),
        "env": (
            "BLINDER_SKINTOKENS_URL",
            "BLINDER_SKINTOKENS_CMD",
            "BLINDER_SKINTOKENS_DIR",
            "BLINDER_SKINTOKENS_PYTHON",
            "BLINDER_SKINTOKENS_STUB",
            "BLINDER_SKINTOKENS_CONFIG",
            "BLINDER_UNIRIG_DIR",
            "BLINDER_UNIRIG_PYTHON",
        ),
        "needles": (
            "SkinTokens is not configured for Blinder.",
            "BLINDER_SKINTOKENS_URL",
            "BLINDER_SKINTOKENS_CMD",
            "BLINDER_SKINTOKENS_DIR",
            "BLINDER_SKINTOKENS_STUB",
            "Blinder does not download VAST-AI/SkinTokens or UniRig",
            "SKINTOKENS.md",
        ),
    },
    {
        "name": "gnm_predict",
        "script": "gnm_predict.py",
        "task": "fit_image",
        "parameters": {"import_to_scene": False},
        "inputs": ("face.png",),
        "env": (
            "BLINDER_GNM_PREDICT_PYTHON",
            "BLINDER_GNM_PREDICT_DEVICE",
            "BLINDER_GNM_PREDICT_STUB",
            "BLINDER_GNM_PREDICT_TFLITE",
            "BLINDER_GNM_PREDICT_CACHE",
            "BLINDER_GNM_PREDICT_VERSION",
            "BLINDER_GNM_PREDICT_VARIANT",
        ),
        "needles": (
            "google-gnm is not installed in this Python.",
            "GNM_PREDICT.md",
            "Blinder does not download prediction weights.",
        ),
    },
    {
        "name": "audio2face",
        "script": "audio2face.py",
        "task": "lipsync",
        "parameters": {},
        "inputs": ("speech.wav",),
        "env": (
            "BLINDER_AUDIO2FACE_URL",
            "BLINDER_AUDIO2FACE_CMD",
            "BLINDER_AUDIO2FACE_DIR",
            "BLINDER_AUDIO2FACE_PYTHON",
            "BLINDER_AUDIO2FACE_STUB",
            "BLINDER_AUDIO2FACE_CONFIG",
        ),
        "needles": (
            "Audio2Face is not configured for Blinder.",
            "BLINDER_AUDIO2FACE_URL",
            "BLINDER_AUDIO2FACE_CMD",
            "BLINDER_AUDIO2FACE_DIR",
            "BLINDER_AUDIO2FACE_STUB",
            "Blinder does not download Audio2Face",
            "AUDIO2FACE.md",
        ),
    },
    {
        "name": "emage",
        "script": "emage.py",
        "task": "gesture",
        "parameters": {},
        "inputs": ("speech.wav",),
        "env": (
            "BLINDER_EMAGE_URL",
            "BLINDER_EMAGE_CMD",
            "BLINDER_EMAGE_DIR",
            "BLINDER_EMAGE_PYTHON",
            "BLINDER_EMAGE_STUB",
            "BLINDER_EMAGE_CONFIG",
        ),
        "needles": (
            "EMAGE is not configured for Blinder.",
            "BLINDER_EMAGE_URL",
            "BLINDER_EMAGE_CMD",
            "BLINDER_EMAGE_DIR",
            "BLINDER_EMAGE_STUB",
            "Blinder does not download EMAGE",
            "EMAGE.md",
        ),
    },
    {
        "name": "mocap_anything",
        "script": "mocap_anything.py",
        "task": "video_to_motion",
        "parameters": {},
        "inputs": ("clip.mp4",),
        "env": (
            "BLINDER_MOCAP_ANYTHING_URL",
            "BLINDER_MOCAP_ANYTHING_CMD",
            "BLINDER_MOCAP_ANYTHING_DIR",
            "BLINDER_MOCAP_ANYTHING_PYTHON",
            "BLINDER_MOCAP_ANYTHING_STUB",
            "BLINDER_MOCAP_ANYTHING_CONFIG",
        ),
        "needles": (
            "MoCapAnything is not configured for Blinder.",
            "BLINDER_MOCAP_ANYTHING_URL",
            "BLINDER_MOCAP_ANYTHING_CMD",
            "BLINDER_MOCAP_ANYTHING_DIR",
            "BLINDER_MOCAP_ANYTHING_STUB",
            "Blinder does not download MoCapAnything",
            "MOCAP_ANYTHING.md",
        ),
    },
)


def installed_kit(binary: Path) -> Path | None:
    kit = binary.resolve().parent / "agent-kit"
    if not kit.is_dir():
        return None
    providers = kit / "providers"
    if not providers.is_dir():
        raise AssertionError(f"Missing installed agent kit providers: {providers}")
    return providers


def stripped_env(extra_drop: tuple[str, ...] = ()) -> dict[str, str]:
    env = os.environ.copy()
    drop = set(_GNM_ENV)
    for spec in _PROVIDERS:
        drop.update(spec["env"])
    drop.update(extra_drop)
    for key in drop:
        env.pop(key, None)
    env.setdefault("PATH", "/usr/bin:/bin")
    return env


def weight_files(root: Path) -> list[Path]:
    found: list[Path] = []
    if not root.exists():
        return found
    for path in root.rglob("*"):
        if path.is_file() and path.name in _WEIGHT_NAMES:
            found.append(path)
    return found


def write_fixtures(root: Path) -> dict[str, Path]:
    files = {
        "mesh.obj": root / "mesh.obj",
        "face.png": root / "face.png",
        "speech.wav": root / "speech.wav",
        "clip.mp4": root / "clip.mp4",
    }
    files["mesh.obj"].write_text(_OBJ, encoding="utf-8")
    files["face.png"].write_bytes(_PNG)
    files["speech.wav"].write_bytes(b"RIFF" + b"\x00" * 64)
    files["clip.mp4"].write_bytes(b"stub-video")
    return files


def write_request(cwd: Path, spec: dict, fixtures: dict[str, Path]) -> None:
    payload = {
        "version": 1,
        "provider": spec["name"],
        "provider_version": "1.0.0",
        "task": spec["task"],
        "parameters": spec["parameters"],
        "inputs": [
            {"path": str(fixtures[name]), "sha256": "0" * 64} for name in spec["inputs"]
        ],
    }
    (cwd / "request.json").write_text(json.dumps(payload), encoding="utf-8")


def test_missing_gnm_weights(binary: Path, home: Path) -> None:
    for key in _GNM_ENV:
        os.environ.pop(key, None)
        assert key not in os.environ, f"{key} must stay unset on a clean host"
    before = weight_files(home)
    client = McpClient(str(binary))
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        report, _ = client.tool("blinder_gnm_head", {"variant": "head", "name": "Missing"})
    finally:
        client.close()
    assert report.get("ok") is False, report
    assert report.get("code") == "DEPENDENCY_MISSING", report
    message = str(report.get("message", ""))
    assert message.startswith("GNM weights are not installed."), message
    assert "BLINDER_GNM_DIR" in message, message
    assert "BLINDER_GNM_MODEL" in message, message
    assert "Blinder does not download weights." in message, message
    after = weight_files(home)
    assert after == before, f"GNM call wrote weight files: {after}"
    cache = home / ".cache" / "blinder" / "gnm"
    leftover = weight_files(cache)
    assert not leftover, f"GNM weights appeared under {cache}: {leftover}"


def test_missing_neural_backends(providers: Path, work: Path) -> None:
    fixtures = write_fixtures(work)
    env = stripped_env()
    for spec in _PROVIDERS:
        adapter = providers / spec["script"]
        assert adapter.is_file(), f"Missing installed adapter: {adapter}"
        job = work / spec["name"]
        job.mkdir()
        write_request(job, spec, fixtures)
        ran = subprocess.run(
            [sys.executable, str(adapter)],
            cwd=job,
            env=env,
            text=True,
            capture_output=True,
            check=False,
            timeout=30,
        )
        assert ran.returncode != 0, (
            f"{spec['name']} succeeded without a backend:\n"
            f"STDOUT:\n{ran.stdout}\nSTDERR:\n{ran.stderr}"
        )
        error_path = job / "error.json"
        assert error_path.is_file(), (
            f"{spec['name']} wrote no error.json\n"
            f"STDOUT:\n{ran.stdout}\nSTDERR:\n{ran.stderr}"
        )
        message = json.loads(error_path.read_text(encoding="utf-8"))["error"]
        for needle in spec["needles"]:
            assert needle in message, (spec["name"], needle, message)
        leftover = weight_files(job)
        assert not leftover, f"{spec['name']} wrote weight files: {leftover}"


def main() -> int:
    binary_arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if not binary_arg:
        print(
            "clean_host_gnm_neural_test needs a relocated Blinder binary",
            file=sys.stderr,
        )
        return 1
    binary = Path(binary_arg)
    if not binary.is_file():
        print(f"Blinder binary is missing: {binary}", file=sys.stderr)
        return 1
    providers = installed_kit(binary)
    if providers is None:
        print(
            "clean_host_gnm_neural_test: skipped "
            "(binary is not a relocated install with agent-kit)"
        )
        return 0
    home = Path(os.environ.get("HOME") or tempfile.mkdtemp(prefix="blinder_clean_host_home_"))
    home.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="blinder_clean_host_gnm_neural_") as tmp:
        work = Path(tmp)
        test_missing_neural_backends(providers, work)
        test_missing_gnm_weights(binary, home)
    print(
        "clean_host_gnm_neural_test: missing GNM weights and neural backends "
        "returned the documented errors"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"clean_host_gnm_neural_test FAILED: {exc}", file=sys.stderr)
        raise
