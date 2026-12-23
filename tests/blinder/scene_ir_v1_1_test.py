#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scene IR v1.1 persistence: lookdev, camera optics, CAD solids, and metadata.

Usage:
    python3 tests/blinder/scene_ir_v1_1_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any


def run_python(blinder_bin: str, expr: str) -> dict[str, Any]:
    proc = subprocess.run(
        [blinder_bin, "--python-expr", expr],
        capture_output=True,
        text=True,
        timeout=180,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"blinder --python-expr failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith("RESULT_JSON:"):
            return json.loads(line[len("RESULT_JSON:") :])
    raise AssertionError(f"Missing RESULT_JSON marker.\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")


def test_v1_0_backward_compatible(blinder_bin: str) -> None:
    start = time.monotonic()
    script = """
import json, blinder

spec = {
    "schema_version": "1.0",
    "name": "LegacyPedestal",
    "units": "meters",
    "objects": [
        {"name": "Base", "kind": "cube", "params": {"size": 1.0}, "location": [0.0, 0.0, 0.5]},
    ],
}
validated = blinder.validate_scene_ir(spec)
assert validated["schema_version"] == "1.0"
compiled = blinder.compile_scene_ir(spec, clear=True)
assert compiled["schema_version"] == "1.0"
assert compiled["objects_created"] == ["Base"]
extracted = blinder.extract_scene_ir()
assert extracted["schema_version"] == "1.0"
assert extracted["objects"][0]["name"] == "Base"
print("RESULT_JSON:" + json.dumps({"ok": True, "schema_version": extracted["schema_version"]}))
"""
    res = run_python(blinder_bin, script)
    assert res["ok"] is True
    elapsed = time.monotonic() - start
    print(f"[PASS] test_v1_0_backward_compatible ({elapsed:.3f}s): v1.0 validates and compiles")


def test_lookdev_camera_solids_roundtrip_and_patch(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_ir_v11_")
    start = time.monotonic()
    try:
        ir_path = os.path.join(tmp, "lookdev_cad.blinder.json")
        script = f"""
import json, os, blinder
from blinder.solid import store

spec = {{
    "schema_version": "1.1",
    "name": "LookdevCad",
    "units": "meters",
    "objects": [
        {{"name": "Hero", "kind": "cube", "params": {{"size": 1.0}}, "location": [0.0, 0.0, 0.5]}},
        {{
            "name": "ShotCam",
            "kind": "camera",
            "location": [0.0, -4.0, 1.5],
            "params": {{"lens": 50.0, "clip_start": 0.05, "clip_end": 250.0, "sensor_width": 32.0, "set_active": True}},
            "dof": {{"use_dof": True, "focus_distance": 4.0, "aperture_fstop": 1.8}},
        }},
    ],
    "lookdev": {{
        "view_transform": "AgX",
        "look": "None",
        "exposure": 0.35,
        "gamma": 1.1,
        "display_device": "sRGB",
        "world": {{"color": [0.12, 0.18, 0.28, 1.0], "strength": 0.8}},
    }},
    "cameras": [
        {{
            "name": "ShotCam",
            "sensor_width": 32.0,
            "clip_start": 0.05,
            "clip_end": 250.0,
            "dof": {{"use_dof": True, "focus_distance": 4.0, "aperture_fstop": 1.8}},
        }}
    ],
    "motion_blur": {{"use_motion_blur": True, "shutter": 0.25}},
    "metadata": {{"tags": ["hero", "cad"], "cloth": "CapeSim", "custom_properties": {{"blinder_audio_ref": "room_tone"}}}},
    "simulation": {{"groom": "HeroGroom", "audio": "room_tone"}},
}}

compiled = blinder.compile_scene_ir(spec, clear=True)
assert compiled["schema_version"] == "1.1", compiled
assert "ShotCam" in compiled["objects_created"]

scene = blinder.context.scene
assert scene.view_settings.view_transform == "AgX"
assert abs(scene.view_settings.exposure - 0.35) < 1e-5
assert abs(scene.view_settings.gamma - 1.1) < 1e-5
assert scene.view_settings.look in ("None", "NONE")
assert scene.world is not None
cam = blinder.data.objects["ShotCam"]
assert cam.data.dof.use_dof is True
assert abs(cam.data.dof.focus_distance - 4.0) < 1e-5
assert abs(cam.data.dof.aperture_fstop - 1.8) < 1e-5
assert abs(cam.data.sensor_width - 32.0) < 1e-5
assert abs(cam.data.clip_start - 0.05) < 1e-5
assert abs(cam.data.clip_end - 250.0) < 1e-5
assert scene.render.use_motion_blur is True
assert abs(scene.render.motion_blur_shutter - 0.25) < 1e-5

import blinder.solid as solid
solid.create("Block", "box", size_mm=[20.0, 12.0, 8.0])
solid.create("Pin", "cylinder", radius_mm=2.0, height_mm=10.0, origin_mm=[30.0, 0.0, 0.0])
solid.sketch(
    "create",
    name="Pad",
    plane="XY",
    profile={{"kind": "rectangle", "width_mm": 10.0, "height_mm": 6.0}},
)
solid.feature("extrude", name="PadSolid", sketch="Pad", distance_mm=4.0)
store.set_face_tag("Block", 0, "base")
solid.mate(
    "define",
    name="Block",
    datum="pin_axis",
    datum_kind="axis",
    origin_mm=[10.0, 6.0, 0.0],
    direction=[0.0, 0.0, 1.0],
)
solid.mate(
    "define",
    name="Pin",
    datum="axis",
    datum_kind="axis",
    origin_mm=[30.0, 0.0, 0.0],
    direction=[0.0, 0.0, 1.0],
)
solid.mate(
    "coaxial",
    name="Pin",
    target="Block",
    moving_datum="axis",
    target_datum="pin_axis",
)

scene["blinder_audio_ref"] = "room_tone"
extracted = blinder.extract_scene_ir()
assert extracted["lookdev"]["view_transform"] == "AgX"
assert abs(extracted["lookdev"]["exposure"] - 0.35) < 1e-5
assert abs(extracted["lookdev"]["gamma"] - 1.1) < 1e-5
assert extracted["lookdev"]["world"]["strength"] == 0.8 or abs(extracted["lookdev"]["world"]["strength"] - 0.8) < 1e-5
assert extracted["solids"]["bodies"]
assert any(body["name"] == "Block" for body in extracted["solids"]["bodies"])
assert any(body["name"] == "PadSolid" for body in extracted["solids"]["bodies"])
assert extracted["solids"]["sketches"]
assert extracted["solids"]["mates"]
assert extracted.get("metadata")
assert extracted.get("simulation")

saved = blinder.save_scene_ir({ir_path!r})
assert os.path.isfile({ir_path!r}) and saved["bytes"] > 200
saved_doc = json.loads(open({ir_path!r}, "r", encoding="utf-8").read())
assert saved_doc["lookdev"]["view_transform"] == "AgX"
assert saved_doc["solids"]["bodies"]

blinder.clear_scene()
scene = blinder.context.scene
scene.view_settings.exposure = 0.0
scene.view_settings.gamma = 1.0
scene.render.use_motion_blur = False
scene.render.motion_blur_shutter = 0.5
if "blinder_audio_ref" in scene:
    del scene["blinder_audio_ref"]
assert len(blinder.list_objects()) == 0
assert store.names() == []
assert store.sketch_names() == []

loaded = blinder.load_scene_ir({ir_path!r})
assert "ShotCam" in loaded["objects_created"]
scene = blinder.context.scene
assert scene.view_settings.view_transform == "AgX"
assert abs(scene.view_settings.exposure - 0.35) < 1e-5
assert abs(scene.view_settings.gamma - 1.1) < 1e-5
assert scene.view_settings.look in ("None", "NONE")
assert scene.world is not None
cam = blinder.data.objects["ShotCam"]
assert cam.data.dof.use_dof is True
assert abs(cam.data.dof.focus_distance - 4.0) < 1e-5
assert abs(cam.data.dof.aperture_fstop - 1.8) < 1e-5
assert abs(cam.data.sensor_width - 32.0) < 1e-5
assert abs(cam.data.clip_start - 0.05) < 1e-5
assert abs(cam.data.clip_end - 250.0) < 1e-5
assert scene.render.use_motion_blur is True

assert "Block" in store.names(), store.names()
assert "Pin" in store.names(), store.names()
assert "PadSolid" in store.names(), store.names()
assert "Pad" in store.sketch_names(), store.sketch_names()
block = store.get("Block")
assert block.face_tags.get(0) == "base" or block.face_tags.get("0") == "base" or "base" in block.face_tags.values()
assert "pin_axis" in block.datums, block.datums
assert store.mates(), store.mates()
reloaded = blinder.extract_scene_ir()
assert reloaded.get("metadata")
assert reloaded.get("simulation")
assert reloaded["simulation"].get("groom") == "HeroGroom" or reloaded.get("metadata", {{}}).get("cloth") == "CapeSim"

patched = blinder.patch_scene_ir(
    {ir_path!r},
    {{
        "set_lookdev": {{
            "view_transform": "AgX",
            "look": "None",
            "exposure": -0.2,
            "gamma": 1.0,
            "display_device": "sRGB",
            "world": {{"color": [0.4, 0.4, 0.45, 1.0], "strength": 1.2}},
        }},
        "upsert_objects": [
            {{
                "name": "ShotCam",
                "kind": "camera",
                "params": {{"lens": 35.0, "clip_start": 0.1, "clip_end": 500.0, "sensor_width": 36.0}},
                "dof": {{"use_dof": True, "focus_distance": 2.5, "aperture_fstop": 2.8}},
            }}
        ],
        "set_cameras": [
            {{
                "name": "ShotCam",
                "sensor_width": 36.0,
                "clip_start": 0.1,
                "clip_end": 500.0,
                "dof": {{"use_dof": True, "focus_distance": 2.5, "aperture_fstop": 2.8}},
            }}
        ],
    }},
    save=True,
    recompile=True,
)
assert patched["compiled"] is not None
scene = blinder.context.scene
assert abs(scene.view_settings.exposure - (-0.2)) < 1e-5
cam = blinder.data.objects["ShotCam"]
assert abs(cam.data.lens - 35.0) < 1e-5
assert abs(cam.data.dof.focus_distance - 2.5) < 1e-5
assert abs(cam.data.sensor_width - 36.0) < 1e-5
assert abs(cam.data.clip_end - 500.0) < 1e-5

print("RESULT_JSON:" + json.dumps({{
    "ok": True,
    "saved_bytes": saved["bytes"],
    "solid_names": store.names(),
    "warnings": loaded.get("warnings", []),
}}))
"""
        res = run_python(blinder_bin, script)
        assert res["ok"] is True, res
        elapsed = time.monotonic() - start
        print(
            f"[PASS] test_lookdev_camera_solids_roundtrip_and_patch ({elapsed:.3f}s): "
            f"lookdev+DOF+solids survive reset/reload and patch ({res['saved_bytes']}B, solids={res['solid_names']})"
        )
        if res.get("warnings"):
            print(f"  compile warnings: {res['warnings']}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder Scene IR v1.1 persistence tests.")
    parser.add_argument("blinder_bin", help="Path to the installed blinder executable.")
    args = parser.parse_args()

    blinder_bin = os.path.abspath(args.blinder_bin)
    if not os.path.isfile(blinder_bin):
        print(f"ERROR: blinder executable not found: {blinder_bin}", file=sys.stderr)
        return 2

    test_v1_0_backward_compatible(blinder_bin)
    test_lookdev_camera_solids_roundtrip_and_patch(blinder_bin)
    print("\nALL SCENE IR V1.1 TESTS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
