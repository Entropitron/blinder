#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Animation pack stitching, root motion, contacts, compression, and export.

    python3 tests/blinder/clip_pack_test.py /path/to/blinder
"""

from __future__ import annotations

import json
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
    body.name = "PackBody"
    created = autorig(action={"create": {
        "mesh": "PackBody",
        "template": "biped",
        "name": "PackRig",
        "weights": {"method": "proximity"},
    }})
    assert created["ok"] is True, created


def test_pack() -> None:
    import blinder
    from blinder.anim_synth import synthesize
    from blinder.clip_pack import build

    blinder.ops.wm.read_factory_settings(use_empty=True)
    _rig()
    synthesize("PackRig", "walk", fps=24, cycles=1, in_place=False)
    synthesize("PackRig", "idle", fps=24, cycles=1, in_place=True)

    with tempfile.TemporaryDirectory(prefix="blinder_clip_pack_") as tmp:
        rooted = build(
            "PackRig",
            str(Path(tmp) / "rooted"),
            clips=["idle", "walk"],
            root_motion=True,
            blend_frames=4,
            fps=24,
        )
        planted = build(
            "PackRig",
            str(Path(tmp) / "planted"),
            clips=["idle", "walk"],
            root_motion=False,
            blend_frames=4,
            fps=24,
        )
        assert rooted["ok"] is True and planted["ok"] is True
        assert rooted["frames"] > 24
        assert planted["root_travel_m"] < 1e-3
        assert rooted["root_travel_m"] > 0.02
        assert rooted["root_travel_m"] > planted["root_travel_m"]
        assert any(event["name"] == "left_foot_down" for event in planted["events"])
        assert any(event["name"] == "right_foot_down" for event in planted["events"])
        assert planted["compression"].get("applied") is True, planted["compression"]
        assert planted["compression"]["candidate_keys"] < planted["compression"]["original_keys"]
        meta = json.loads(Path(planted["metadata"]).read_text(encoding="utf-8"))
        assert meta["events"]
        assert Path(planted["glb"]).stat().st_size > 64
        assert Path(planted["usdz"]).stat().st_size > 64
        # The stitched action changes pose across the walk section.
        arm = blinder.data.objects["PackRig"]
        blinder.context.scene.frame_set(1)
        blinder.context.view_layer.update()
        first = arm.pose.bones["thigh_l"].rotation_quaternion.copy()
        blinder.context.scene.frame_set(max(2, planted["frames"] - 8))
        blinder.context.view_layer.update()
        mid = arm.pose.bones["thigh_l"].rotation_quaternion
        assert abs(first.dot(mid)) < 0.999


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_clip_pack_host_")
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
        if proc.returncode != 0 or "clip_pack_test:" not in proc.stdout:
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
            print("clip_pack_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("clip_pack_test: stitch, root motion, contacts, and export passed")
        return 0
    test_pack()
    print("clip_pack_test: stitch, root motion, contacts, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"clip_pack_test FAILED: {exc}", file=sys.stderr)
        raise
