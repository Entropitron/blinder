#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Offline Audio2Face provider checks. No GPU, weights, or Blinder binary.

Usage:
    python3 tests/blinder/audio2face_provider_test.py
"""

from __future__ import annotations

import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ADAPTER = REPO / "scripts/blinder_agent_kit/providers/audio2face.py"

ENV_KEYS = (
    "BLINDER_AUDIO2FACE_URL",
    "BLINDER_AUDIO2FACE_CMD",
    "BLINDER_AUDIO2FACE_DIR",
    "BLINDER_AUDIO2FACE_PYTHON",
    "BLINDER_AUDIO2FACE_STUB",
    "BLINDER_AUDIO2FACE_CONFIG",
)


def write_wav(path: Path, seconds: float = 0.4, rate: int = 16000) -> None:
    count = int(rate * seconds)
    frames = bytearray()
    for index in range(count):
        sample = int(16000 * math.sin(2.0 * math.pi * 180.0 * index / rate))
        frames.extend(struct.pack("<h", sample))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(bytes(frames))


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


def write_request(cwd: Path, inputs: list[Path], parameters: dict | None = None) -> None:
    payload = {
        "version": 1,
        "provider": "audio2face",
        "provider_version": "1.0.0",
        "task": "lipsync",
        "parameters": parameters or {},
        "inputs": [{"path": str(path), "sha256": "0" * 64} for path in inputs],
    }
    (cwd / "request.json").write_text(json.dumps(payload), encoding="utf-8")


def test_direct() -> None:
    root = Path(tempfile.mkdtemp(prefix="blinder_audio2face_"))
    try:
        printed = run_adapter(["--print-registry"], root)
        assert printed.returncode == 0, printed.stderr
        document = json.loads(printed.stdout)
        spec = document["providers"]["audio2face"]
        assert spec["tasks"] == ["lipsync"]
        assert spec["outputs"] == ["curves"]
        assert "fps" in spec["parameters"]["properties"]
        assert spec["parameters"]["properties"]["fps"]["default"] == 30

        wav = root / "speech.wav"
        write_wav(wav)

        missing = root / "missing"
        missing.mkdir()
        write_request(missing, [wav])
        absent = run_adapter([], missing)
        assert absent.returncode != 0
        message = json.loads((missing / "error.json").read_text(encoding="utf-8"))["error"]
        assert "AUDIO2FACE.md" in message
        assert "BLINDER_AUDIO2FACE_URL" in message
        assert "BLINDER_AUDIO2FACE_CMD" in message
        assert "BLINDER_AUDIO2FACE_DIR" in message

        stub = root / "stub"
        stub.mkdir()
        write_request(stub, [wav], {"fps": 30, "blink": True, "nods": True})
        ran = run_adapter([], stub, {"BLINDER_AUDIO2FACE_STUB": "1"})
        assert ran.returncode == 0, ran.stderr
        curves = json.loads((stub / "curves.json").read_text(encoding="utf-8"))
        assert curves["fps"] == 30
        assert curves["frames"]
        assert any(frame["shapes"].get("jaw_drop", 0.0) > 0.05 for frame in curves["frames"])
        assert any("eyes_closed_l" in frame["shapes"] for frame in curves["frames"])
        result = json.loads((stub / "result.json").read_text(encoding="utf-8"))
        assert result["metadata"]["adapter"] == "audio2face"
        assert result["artifacts"][0] == {"type": "curves", "path": "curves.json"}
        progress = json.loads((stub / "progress.json").read_text(encoding="utf-8"))
        assert progress["fraction"] == 1.0

        other = root / "clip.mp3"
        other.write_bytes(b"not-a-real-mp3" * 20)
        synth = root / "synth"
        synth.mkdir()
        write_request(synth, [other], {"emotion": "happy"})
        synth_run = run_adapter([], synth, {"BLINDER_AUDIO2FACE_STUB": "true"})
        assert synth_run.returncode == 0, synth_run.stderr
        synth_curves = json.loads((synth / "curves.json").read_text(encoding="utf-8"))
        assert synth_curves["frames"]
        synth_result = json.loads((synth / "result.json").read_text(encoding="utf-8"))
        assert synth_result["metadata"]["source"] == "synthetic"

        bad = root / "notes.txt"
        bad.write_text("nope", encoding="utf-8")
        bad_job = root / "bad-input"
        bad_job.mkdir()
        write_request(bad_job, [bad])
        rejected = run_adapter([], bad_job, {"BLINDER_AUDIO2FACE_STUB": "1"})
        assert rejected.returncode != 0
        assert (bad_job / "error.json").is_file()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    test_direct()
    print("audio2face_provider_test: stub curves, missing backend, and registry passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"audio2face_provider_test FAILED: {exc}", file=sys.stderr)
        raise
