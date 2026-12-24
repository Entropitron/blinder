#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Offline SkinTokens provider checks. No network, GPU, weights, or Blinder binary.

Usage:
    python3 tests/blinder/skintokens_provider_test.py
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ADAPTER = REPO / "scripts/blinder_agent_kit/providers/skintokens.py"
NEURAL = REPO / "scripts/modules/blinder/neural_rig.py"
BIPED = REPO / "scripts/modules/blinder/autorig/data/biped.json"
QUAD = REPO / "scripts/modules/blinder/autorig/data/quadruped.json"

ENV_KEYS = (
    "BLINDER_SKINTOKENS_URL",
    "BLINDER_SKINTOKENS_CMD",
    "BLINDER_SKINTOKENS_DIR",
    "BLINDER_SKINTOKENS_PYTHON",
    "BLINDER_SKINTOKENS_STUB",
    "BLINDER_SKINTOKENS_CONFIG",
    "BLINDER_UNIRIG_DIR",
    "BLINDER_UNIRIG_PYTHON",
)


def load_neural():
    spec = importlib.util.spec_from_file_location("blinder_neural_rig", NEURAL)
    if spec is None or spec.loader is None:
        raise AssertionError("neural_rig.py could not be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


def write_request(cwd: Path, inputs: list[Path], parameters: dict | None = None, task: str = "autorig") -> None:
    payload = {
        "version": 1,
        "provider": "skintokens",
        "provider_version": "1.0.0",
        "task": task,
        "parameters": parameters or {},
        "inputs": [{"path": str(path), "sha256": "0" * 64} for path in inputs],
    }
    (cwd / "request.json").write_text(json.dumps(payload), encoding="utf-8")


def write_obj(path: Path) -> None:
    path.write_text(
        "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\n"
        "v 0 0 2\nv 1 0 2\nv 1 1 2\nv 0 1 2\n"
        "f 1 2 3 4\nf 5 6 7 8\n",
        encoding="utf-8",
    )


def joint_names(path: Path) -> list[str]:
    document = json.loads(path.read_text(encoding="utf-8"))
    return [joint["name"] for joint in document["joints"]]


def template_names(path: Path) -> list[str]:
    document = json.loads(path.read_text(encoding="utf-8"))
    return [joint["name"] for joint in document["joints"]]


def test_print_registry(root: Path) -> None:
    printed = run_adapter(["--print-registry"], root)
    assert printed.returncode == 0, printed.stderr
    document = json.loads(printed.stdout)
    spec = document["providers"]["skintokens"]
    assert spec["tasks"] == ["autorig", "rig"]
    assert spec["outputs"] == ["rig"]
    assert spec["hardware"] == "cuda"
    stub_printed = run_adapter(["--print-registry"], root, {"BLINDER_SKINTOKENS_STUB": "1"})
    assert stub_printed.returncode == 0, stub_printed.stderr
    stub_spec = json.loads(stub_printed.stdout)["providers"]["skintokens"]
    assert stub_spec["hardware"] == "cpu"
    props = spec["parameters"]["properties"]
    assert props["backend"]["enum"] == ["skintokens", "unirig"]
    assert props["template_hint"]["default"] == "auto"
    assert props["max_influences"]["maximum"] == 8
    assert props["import_rig"]["default"] is True
    assert "command" in spec


def test_missing_backend(root: Path) -> None:
    mesh = root / "hero.obj"
    write_obj(mesh)
    job = root / "missing"
    job.mkdir()
    write_request(job, [mesh])
    absent = run_adapter([], job)
    assert absent.returncode != 0
    message = json.loads((job / "error.json").read_text(encoding="utf-8"))["error"]
    assert "SKINTOKENS.md" in message
    assert "BLINDER_SKINTOKENS_URL" in message
    assert "BLINDER_SKINTOKENS_CMD" in message
    assert "BLINDER_SKINTOKENS_DIR" in message
    assert "BLINDER_SKINTOKENS_STUB" in message


def test_stub_biped(root: Path) -> None:
    mesh = root / "hero.obj"
    write_obj(mesh)
    job = root / "biped"
    job.mkdir()
    write_request(job, [mesh], {"template_hint": "auto", "import_rig": True})
    ran = run_adapter([], job, {"BLINDER_SKINTOKENS_STUB": "1"})
    assert ran.returncode == 0, ran.stderr
    rig = json.loads((job / "rig.json").read_text(encoding="utf-8"))
    assert rig["version"] == 1
    assert rig["up"] == "z"
    assert rig["template_hint"] == "biped"
    assert joint_names(job / "rig.json") == template_names(BIPED)
    assert "weights" not in rig
    result = json.loads((job / "result.json").read_text(encoding="utf-8"))
    assert result["artifacts"] == [{"type": "rig", "path": "rig.json"}]
    meta = result["metadata"]
    assert meta["adapter"] == "skintokens"
    assert meta["stub"] is True
    assert meta["import_rig"] is True
    assert meta["backend"] == "skintokens"
    assert meta["template_hint"] == "biped"


def test_stub_quadruped(root: Path) -> None:
    mesh = root / "farm_dog.obj"
    write_obj(mesh)
    job = root / "quad"
    job.mkdir()
    write_request(job, [mesh], {"template_hint": "auto"}, task="rig")
    ran = run_adapter([], job, {"BLINDER_SKINTOKENS_STUB": "true"})
    assert ran.returncode == 0, ran.stderr
    rig = json.loads((job / "rig.json").read_text(encoding="utf-8"))
    assert rig["template_hint"] == "quadruped"
    assert joint_names(job / "rig.json") == template_names(QUAD)
    hinted = root / "quad-hint"
    hinted.mkdir()
    human = root / "hero.obj"
    write_request(hinted, [human], {"template_hint": "quadruped", "backend": "unirig"})
    ran_hint = run_adapter([], hinted, {"BLINDER_SKINTOKENS_STUB": "yes"})
    assert ran_hint.returncode == 0, ran_hint.stderr
    hinted_rig = json.loads((hinted / "rig.json").read_text(encoding="utf-8"))
    assert hinted_rig["template_hint"] == "quadruped"
    result = json.loads((hinted / "result.json").read_text(encoding="utf-8"))
    assert result["metadata"]["backend"] == "unirig"
    assert result["metadata"]["stub"] is True


def test_load_prediction(root: Path, neural) -> None:
    mesh = root / "hero.obj"
    write_obj(mesh)
    job = root / "load"
    job.mkdir()
    write_request(job, [mesh])
    ran = run_adapter([], job, {"BLINDER_SKINTOKENS_STUB": "1"})
    assert ran.returncode == 0, ran.stderr
    loaded = neural.load_prediction(job)
    assert loaded["up"] == "z"
    assert loaded["template_hint"] == "biped"
    assert [joint["name"] for joint in loaded["joints"]] == template_names(BIPED)
    again = neural.load_prediction(job / "rig.json")
    assert again["joints"][0]["name"] == "root"

    bad = root / "bad.json"
    bad.write_text("{", encoding="utf-8")
    try:
        neural.load_prediction(bad)
        raise AssertionError("invalid JSON was accepted")
    except ValueError as exc:
        assert "invalid" in str(exc).lower()

    empty = root / "empty.json"
    empty.write_text(json.dumps({"version": 1, "up": "z", "joints": []}), encoding="utf-8")
    try:
        neural.load_prediction(empty)
        raise AssertionError("empty joints were accepted")
    except ValueError as exc:
        assert "joints" in str(exc).lower()

    yup = root / "yup.json"
    yup.write_text(
        json.dumps({
            "version": 1,
            "up": "y",
            "joints": [{"name": "root", "parent": None, "head": [0, 0, 0], "tail": [0, 1, 0]}],
        }),
        encoding="utf-8",
    )
    try:
        neural.load_prediction(yup)
        raise AssertionError("Y-up prediction was accepted")
    except ValueError as exc:
        assert "Z-up" in str(exc)

    missing_dir = root / "no-rig"
    missing_dir.mkdir()
    try:
        neural.load_prediction(missing_dir)
        raise AssertionError("directory without rig.json was accepted")
    except ValueError as exc:
        assert "rig.json" in str(exc)


def test_apply_if_blinder(root: Path, neural) -> None:
    try:
        import blinder
    except ImportError:
        print("skintokens_provider_test: skip apply_prediction (blinder is not importable)")
        return
    from blinder.api import create_cube

    cube = create_cube("NeuralCube", size=2.0)
    mesh = root / "cube.obj"
    write_obj(mesh)
    job = root / "apply"
    job.mkdir()
    write_request(job, [mesh], {"name": "NeuralRig"})
    ran = run_adapter([], job, {"BLINDER_SKINTOKENS_STUB": "1"})
    assert ran.returncode == 0, ran.stderr
    result = neural.apply_prediction(cube.name, str(job), name="NeuralRig", max_influences=4)
    assert result["ok"] is True
    assert result["mesh"] == cube.name
    assert result["armature"] == "NeuralRig"
    assert result["joints"] == len(template_names(BIPED))
    assert result["weighted"] is False
    assert result["template_hint"] == "biped"
    arm = blinder.data.objects[result["armature"]]
    assert "blinder_neural_rig" in arm
    try:
        neural.apply_prediction("MissingMesh", str(job))
        raise AssertionError("missing mesh was accepted")
    except ValueError as exc:
        assert "not found" in str(exc).lower() or "Mesh" in str(exc)


def main() -> int:
    neural = load_neural()
    root = Path(tempfile.mkdtemp(prefix="blinder_skintokens_"))
    try:
        test_print_registry(root)
        test_missing_backend(root)
        test_stub_biped(root)
        test_stub_quadruped(root)
        test_load_prediction(root, neural)
        test_apply_if_blinder(root, neural)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print("skintokens_provider_test: ok")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"skintokens_provider_test FAILED: {exc}", file=sys.stderr)
        raise
