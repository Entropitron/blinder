#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Offline EMAGE provider checks. No GPU, weights, or Blinder binary.

Usage:
    python3 tests/blinder/emage_provider_test.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ADAPTER = REPO / "scripts/blinder_agent_kit/providers/emage.py"

ENV_KEYS = (
    "BLINDER_EMAGE_URL",
    "BLINDER_EMAGE_CMD",
    "BLINDER_EMAGE_DIR",
    "BLINDER_EMAGE_PYTHON",
    "BLINDER_EMAGE_STUB",
    "BLINDER_EMAGE_CONFIG",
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


def write_request(cwd: Path, inputs: list[Path], parameters: dict | None = None) -> None:
    payload = {
        "version": 1,
        "provider": "emage",
        "provider_version": "1.0.0",
        "task": "gesture",
        "parameters": parameters or {},
        "inputs": [{"path": str(path), "sha256": "0" * 64} for path in inputs],
    }
    (cwd / "request.json").write_text(json.dumps(payload), encoding="utf-8")


def test_direct() -> None:
    root = Path(tempfile.mkdtemp(prefix="blinder_emage_"))
    try:
        printed = run_adapter(["--print-registry"], root)
        assert printed.returncode == 0, printed.stderr
        document = json.loads(printed.stdout)
        spec = document["providers"]["emage"]
        assert spec["tasks"] == ["gesture"]
        assert spec["outputs"] == ["motion"]
        assert spec["parameters"]["properties"]["fps"]["default"] == 30

        audio = root / "speech.wav"
        audio.write_bytes(b"RIFF" + b"\x00" * 64)

        missing = root / "missing"
        missing.mkdir()
        write_request(missing, [audio])
        absent = run_adapter([], missing)
        assert absent.returncode != 0
        message = json.loads((missing / "error.json").read_text(encoding="utf-8"))["error"]
        assert "EMAGE.md" in message
        assert "BLINDER_EMAGE_URL" in message
        assert "BLINDER_EMAGE_CMD" in message
        assert "BLINDER_EMAGE_DIR" in message

        stub = root / "stub"
        stub.mkdir()
        write_request(stub, [audio], {"fps": 30, "frames": 12, "seed": 4})
        ran = run_adapter([], stub, {"BLINDER_EMAGE_STUB": "1"})
        assert ran.returncode == 0, ran.stderr
        bvh = (stub / "generated.bvh").read_text(encoding="utf-8")
        assert bvh.startswith("HIERARCHY")
        assert "ROOT Hips" in bvh
        assert "JOINT LeftArm" in bvh
        assert "JOINT Spine" in bvh
        assert "Frames: 12" in bvh
        motion = json.loads((stub / "motion.json").read_text(encoding="utf-8"))
        assert motion["skeleton"] == "biped"
        result = json.loads((stub / "result.json").read_text(encoding="utf-8"))
        assert result["metadata"]["adapter"] == "emage"
        paths = {item["path"] for item in result["artifacts"]}
        assert paths == {"generated.bvh", "motion.json"}
        progress = json.loads((stub / "progress.json").read_text(encoding="utf-8"))
        assert progress["fraction"] == 1.0

        other = root / "other.wav"
        other.write_bytes(b"RIFF" + b"\x01" * 80)
        second = root / "second"
        second.mkdir()
        write_request(second, [other], {"frames": 12, "seed": 4})
        ran_other = run_adapter([], second, {"BLINDER_EMAGE_STUB": "1"})
        assert ran_other.returncode == 0, ran_other.stderr
        assert (second / "generated.bvh").read_text(encoding="utf-8") != bvh
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    test_direct()
    print("emage_provider_test: stub BVH, missing backend, and registry passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"emage_provider_test FAILED: {exc}", file=sys.stderr)
        raise
