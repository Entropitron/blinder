#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Video pose ingest: denoise, ground lock, retarget, and export.

    python3 tests/blinder/video_motion_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def _rig():
    import blinder
    from blinder.autorig import autorig

    parts = [
        blinder.create_cylinder("Torso", radius=0.09, depth=0.42, segments=6, location=(0.0, 0.0, 0.95), calc_uvs=False),
        blinder.create_uv_sphere("Head", radius=0.08, segments=6, rings=4, location=(0.0, 0.0, 1.24), calc_uvs=False),
        blinder.create_cylinder("LegL", radius=0.04, depth=0.7, segments=6, location=(0.08, 0.0, 0.4), calc_uvs=False),
        blinder.create_cylinder("LegR", radius=0.04, depth=0.7, segments=6, location=(-0.08, 0.0, 0.4), calc_uvs=False),
    ]
    objects = [blinder.data.objects[item] if isinstance(item, str) else item for item in parts]
    for obj in objects:
        obj.select_set(True)
    blinder.context.view_layer.objects.active = objects[0]
    blinder.ops.object.join()
    body = blinder.context.view_layer.objects.active
    body.name = "VideoBody"
    created = autorig(action={"create": {
        "mesh": "VideoBody",
        "template": "biped",
        "name": "VideoRig",
        "weights": {"method": "proximity"},
    }})
    assert created["ok"] is True, created


def _track(path: Path, noisy: bool) -> None:
    frames = 24
    joints = {name: [] for name in ("Hips", "LeftUpLeg", "LeftLeg", "LeftFoot", "RightUpLeg", "RightLeg", "RightFoot")}
    rng = np_rng()
    for index in range(frames):
        phase = (index / (frames - 1)) * math.tau
        lift_l = 0.04 * max(0.0, math.sin(phase))
        lift_r = 0.04 * max(0.0, math.sin(phase + math.pi))
        sway = 0.03 * math.sin(phase)
        joints["Hips"].append([sway, 0.02 * index, 0.95])
        joints["LeftUpLeg"].append([0.1 + sway, 0.02 * index, 0.85])
        joints["LeftLeg"].append([0.1 + sway, 0.02 * index + 0.04 * math.sin(phase), 0.45 + lift_l])
        joints["LeftFoot"].append([0.1 + sway, 0.02 * index, 0.05 + lift_l])
        joints["RightUpLeg"].append([-0.1 + sway, 0.02 * index, 0.85])
        joints["RightLeg"].append([-0.1 + sway, 0.02 * index + 0.04 * math.sin(phase + math.pi), 0.45 + lift_r])
        joints["RightFoot"].append([-0.1 + sway, 0.02 * index, 0.05 + lift_r])
    if noisy:
        for samples in joints.values():
            for sample in samples:
                sample[0] += float(rng.normal(0.0, 0.012))
                sample[1] += float(rng.normal(0.0, 0.012))
                sample[2] += float(rng.normal(0.0, 0.012))
    path.write_text(json.dumps({
        "fps": 24,
        "up": "z",
        "joints": joints,
        "parents": {
            "LeftUpLeg": "Hips",
            "LeftLeg": "LeftUpLeg",
            "LeftFoot": "LeftLeg",
            "RightUpLeg": "Hips",
            "RightLeg": "RightUpLeg",
            "RightFoot": "RightLeg",
        },
    }), encoding="utf-8")


def np_rng():
    import numpy as np
    return np.random.default_rng(7)


def test_video() -> None:
    import blinder
    from blinder.video_motion import ingest

    blinder.ops.wm.read_factory_settings(use_empty=True)
    _rig()
    with tempfile.TemporaryDirectory(prefix="blinder_video_motion_") as tmp:
        track = Path(tmp) / "pose.json"
        _track(track, noisy=True)
        report = ingest("VideoRig", str(track), backend="json", denoise="both", foot_lock=True)
        assert report["ok"] is True, report
        assert report["jitter_after"] < report["jitter_before"] * 0.7, report
        assert report["frames"][1] > report["frames"][0]
        assert "thigh_l" in report["mapping"] or "foot_l" in report["mapping"]

        arm = blinder.data.objects["VideoRig"]
        lows = []
        for frame in range(report["frames"][0], report["frames"][1] + 1):
            blinder.context.scene.frame_set(frame)
            blinder.context.view_layer.update()
            for name in ("foot_l", "foot_r"):
                if name in arm.pose.bones:
                    lows.append(float((arm.matrix_world @ arm.pose.bones[name].tail).z))
        assert lows and min(lows) > -0.05, min(lows)
        assert min(lows) < 0.2, min(lows)

        blinder.context.scene.frame_set(report["frames"][0])
        blinder.context.view_layer.update()
        first_foot = (arm.matrix_world @ arm.pose.bones["foot_l"].tail).copy()
        blinder.context.scene.frame_set(report["frames"][0] + 6)
        blinder.context.view_layer.update()
        mid_foot = arm.matrix_world @ arm.pose.bones["foot_l"].tail
        assert (mid_foot - first_foot).length > 0.05

        glb = str(Path(tmp) / "video.glb")
        usd = str(Path(tmp) / "video.usda")
        blinder.ops.export_scene.gltf(filepath=glb, export_format="GLB", export_animations=True, export_skins=True)
        blinder.ops.wm.usd_export(filepath=usd, export_animation=True, export_armatures=True)
        assert Path(glb).stat().st_size > 64
        text = Path(usd).read_text(encoding="utf-8", errors="replace")
        assert "VideoRig" in text or "thigh_l" in text


def test_npz_parents() -> None:
    import numpy as np
    from blinder.video_motion import _load_npz

    frames = 4
    joints = {
        "Hips": np.tile(np.array([[0.0, 0.0, 0.95]]), (frames, 1)),
        "LeftUpLeg": np.tile(np.array([[0.1, 0.0, 0.85]]), (frames, 1)),
        "LeftLeg": np.tile(np.array([[0.1, 0.0, 0.45]]), (frames, 1)),
    }
    with tempfile.TemporaryDirectory(prefix="blinder_video_parents_") as tmp:
        missing = Path(tmp) / "missing.npz"
        np.savez(missing, fps=np.array(24.0), **joints)
        try:
            _load_npz(missing)
            raise AssertionError("missing npz parents should fail")
        except ValueError as exc:
            assert "missing parents" in str(exc), exc

        numeric = Path(tmp) / "numeric.npz"
        np.savez(numeric, fps=np.array(24.0), parents=np.array([-1, 0, 1], dtype=np.int32), **joints)
        order = [name for name in np.load(numeric, allow_pickle=False).files if name not in ("fps", "parents")]
        loaded = _load_npz(numeric)
        assert loaded["parents"][order[0]] is None
        assert loaded["parents"][order[1]] == order[0]
        assert loaded["parents"][order[2]] == order[1]

        named = Path(tmp) / "named.npz"
        np.savez(named, fps=np.array(24.0), **joints)
        named_order = [name for name in np.load(named, allow_pickle=False).files if name not in ("fps", "parents")]
        np.savez(named, fps=np.array(24.0), parents=np.array(["", named_order[0], named_order[1]]), **joints)
        named_order = [name for name in np.load(named, allow_pickle=False).files if name not in ("fps", "parents")]
        loaded = _load_npz(named)
        assert loaded["parents"][named_order[0]] is None
        assert loaded["parents"][named_order[1]] == named_order[0]
        assert loaded["parents"][named_order[2]] == named_order[1]

        unknown = Path(tmp) / "unknown.npz"
        np.savez(unknown, fps=np.array(24.0), parents=np.array(["", "Hips", "MissingJoint"]), **joints)
        try:
            _load_npz(unknown)
            raise AssertionError("unknown npz parent names should fail")
        except ValueError as exc:
            assert "unknown joint" in str(exc), exc
            assert "MissingJoint" in str(exc), exc


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_video_motion_host_")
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
        proc = subprocess.run(
            [binary, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=240,
        )
        if proc.returncode != 0 or "video_motion_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if not binary:
            print("video_motion_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("video_motion_test: denoise, ground lock, retarget, and export passed")
        return 0
    test_npz_parents()
    test_video()
    print("video_motion_test: denoise, ground lock, retarget, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"video_motion_test FAILED: {exc}", file=sys.stderr)
        raise
