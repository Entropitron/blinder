#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Lip-sync curves and, with a Blinder binary, baked export.

    python3 tests/blinder/gnm_lipsync_test.py
    python3 tests/blinder/gnm_lipsync_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import types
import wave
from pathlib import Path

try:
    import numpy as np
except ModuleNotFoundError:
    np = None

ROOT = Path(__file__).resolve().parents[2]


def load_lipsync():
    modules = ROOT / "scripts" / "modules"
    sys.path.insert(0, str(modules))
    if "blinder" not in sys.modules:
        package = types.ModuleType("blinder")
        package.__path__ = [str(modules / "blinder")]
        package.__package__ = "blinder"
        sys.modules["blinder"] = package
    import importlib

    return importlib.import_module("blinder.gnm.lipsync")


def write_wav(path: Path) -> None:
    rate = 16000
    time = np.arange(rate // 2) / rate
    tone = 0.6 * np.sin(2.0 * np.pi * 180.0 * time)
    pcm = np.clip(tone * 32767.0, -32767, 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm.tobytes())


def test_curves(lipsync) -> None:
    with tempfile.TemporaryDirectory(prefix="blinder_lipsync_") as tmp:
        path = Path(tmp) / "tone.wav"
        write_wav(path)
        curves = lipsync.curves_from_wav(str(path), 24.0)
    assert curves
    assert max(curve["shapes"].get("jaw_drop", 0.0) for curve in curves) > 0.2
    spoken = lipsync.curves_from_transcript("mama", 24.0)
    assert any(curve["shapes"].get("lip_pressor_l", 0.0) > 0.0 for curve in spoken)
    timed = lipsync.curves_from_transcript(
        [{"start": 0.0, "end": 0.2, "phoneme": "AA"}, {"start": 0.2, "end": 0.4, "viseme": "mbp"}],
        24.0,
    )
    assert timed[0]["shapes"]["jaw_drop"] > 0.5
    long_curves = lipsync.curves_from_transcript("a" * 40, 24.0)
    idle = lipsync.add_idle(long_curves, 24.0, blink=True, saccades=True, nods=True)
    assert any(curve["shapes"].get("eyes_closed_l", 0.0) > 0.0 for curve in idle)
    assert any(abs(curve["nod"]) > 0.0 for curve in idle)


def test_bake_and_export() -> None:
    import blinder
    from blinder.gnm.lipsync import lipsync

    mesh = blinder.data.meshes.new("LipMesh")
    mesh.from_pydata([(0, 0, 0), (0.1, 0, 0), (0, 0.1, 0)], [], [(0, 1, 2)])
    mesh.update()
    obj = blinder.data.objects.new("LipFace", mesh)
    blinder.context.scene.collection.objects.link(obj)
    obj.shape_key_add(name="Basis", from_mix=False)
    for name in ("jaw_drop", "lip_pressor_l", "lip_pressor_r", "eyes_closed_l", "eyes_closed_r", "eyes_look_left_l", "eyes_look_left_r"):
        key = obj.shape_key_add(name=name, from_mix=False)
        key.data[0].co.z += 0.01
    arm_data = blinder.data.armatures.new("LipRig")
    arm = blinder.data.objects.new("LipRig", arm_data)
    blinder.context.scene.collection.objects.link(arm)
    blinder.context.view_layer.objects.active = arm
    blinder.ops.object.mode_set(mode="EDIT")
    head = arm_data.edit_bones.new("head")
    head.head = (0.0, 0.0, 0.1)
    head.tail = (0.0, 0.0, 0.2)
    jaw = arm_data.edit_bones.new("jaw")
    jaw.head = (0.0, 0.0, 0.05)
    jaw.tail = (0.0, -0.05, 0.0)
    jaw.parent = head
    blinder.ops.object.mode_set(mode="OBJECT")
    modifier = obj.modifiers.new(name="Lip", type="ARMATURE")
    modifier.object = arm
    obj.parent = arm

    with tempfile.TemporaryDirectory(prefix="blinder_lipsync_scene_") as tmp:
        wav = Path(tmp) / "tone.wav"
        write_wav(wav)
        report = lipsync(name="LipFace", audio=str(wav), fps=24.0)
        assert report["ok"] is True
        assert report["frames"] > 4
        assert report["jaw"] is True
        assert obj.data.shape_keys.animation_data is not None
        glb = str(Path(tmp) / "lipsync.glb")
        usd = str(Path(tmp) / "lipsync.usda")
        blinder.ops.export_scene.gltf(
            filepath=glb,
            export_format="GLB",
            export_animations=True,
            export_morph=True,
            export_skins=True,
        )
        blinder.ops.wm.usd_export(
            filepath=usd,
            export_animation=True,
            export_shapekeys=True,
            export_armatures=True,
        )
        glb_bytes = Path(glb).read_bytes()
        usd_text = Path(usd).read_text(encoding="utf-8", errors="replace")
    assert b"jaw_drop" in glb_bytes
    assert b"jaw" in glb_bytes
    assert "jaw_drop" in usd_text or "jaw" in usd_text
    spoken = lipsync(name="LipFace", transcript="oh", fps=24.0, blink=False, saccades=False, nods=False)
    assert spoken["ok"] is True


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_lipsync_host_")
    script_path = os.path.join(tmp, "script.py")
    test_path = str(Path(__file__).resolve())
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(f"""
                import runpy
                import sys
                sys.argv = [{test_path!r}, {binary!r}]
                runpy.run_path(sys.argv[0], run_name="__main__")
            """).lstrip("\n"))
        proc = subprocess.run([binary, "--background", "--python", script_path], capture_output=True, text=True, timeout=180)
        if proc.returncode != 0 or "gnm_lipsync_test:" not in proc.stdout:
            raise AssertionError(f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    if np is None:
        if not binary:
            print("gnm_lipsync_test needs NumPy, or a Blinder binary whose Python has it", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        return 0
    lipsync = load_lipsync()
    test_curves(lipsync)
    if binary:
        try:
            import blinder
            inside = hasattr(blinder, "data")
        except ModuleNotFoundError:
            inside = False
        if inside:
            test_bake_and_export()
        else:
            _run_under_blinder(binary)
    print("gnm_lipsync_test: curves and export checks passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"gnm_lipsync_test FAILED: {exc}", file=sys.stderr)
        raise
