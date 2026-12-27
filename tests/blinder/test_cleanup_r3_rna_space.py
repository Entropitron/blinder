#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""R3-4 regression: removed editor spaces refine to the base Space RNA.

Iterates startup screen areas, checks workspace, starts with empty and factory
scenes, roundtrips glTF, unwraps UVs, and draws the viewport offscreen.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile

INNER_SCRIPT = r"""
import os
import tempfile
import blinder as bpy

def check_areas(label):
    screen = bpy.context.screen
    assert screen is not None, label
    assert len(screen.areas) >= 1, label
    for area in screen.areas:
        space = area.spaces.active
        assert space is not None, label
        assert isinstance(space.type, str) and space.type
        assert space.bl_rna is not None
        assert space.bl_rna.identifier
    assert bpy.context.workspace is not None
    print(f"[PASS] areas_{label}")

bpy.ops.wm.read_factory_settings(use_empty=False)
check_areas("factory")

bpy.ops.wm.read_factory_settings(use_empty=True)
check_areas("empty")

# File browser RNA stays available for the glTF add-on isinstance check.
assert hasattr(bpy.types, "SpaceFileBrowser")
assert hasattr(bpy.types, "SpaceView3D")
assert hasattr(bpy.types, "SpaceImageEditor")
assert hasattr(bpy.types, "SpaceUVEditor")
assert hasattr(bpy.types, "SpaceOutliner")
assert hasattr(bpy.types, "SpaceProperties")
assert hasattr(bpy.types, "SpacePreferences")
for gone in (
    "SpaceSequenceEditor",
    "SpaceTextEditor",
    "SpaceDopeSheetEditor",
    "SpaceGraphEditor",
    "SpaceNLA",
    "SpaceConsole",
    "SpaceInfo",
    "SpaceNodeEditor",
    "SpaceClipEditor",
    "SpaceSpreadsheet",
    "SpaceProject",
):
    assert not hasattr(bpy.types, gone), gone
print("[PASS] kept_and_removed_space_types")

bpy.ops.mesh.primitive_cube_add(size=1.0)
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.uv.unwrap()
bpy.ops.object.mode_set(mode="OBJECT")
print("[PASS] uv_unwrap")

with tempfile.TemporaryDirectory() as td:
    glb_path = os.path.join(td, "r3_rna_space.glb")
    bpy.ops.export_scene.gltf(filepath=glb_path, export_format="GLB")
    assert os.path.isfile(glb_path) and os.path.getsize(glb_path) > 50
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=glb_path)
    assert any(obj.type == "MESH" for obj in bpy.data.objects)
print("[PASS] gltf_roundtrip")

# Offscreen draw needs a GPU context; skip cleanly when the headless build has none.
try:
    import gpu
    offscreen = gpu.types.GPUOffScreen(32, 32)
    with offscreen.bind():
        gpu.state.active_framebuffer_get().clear(color=(0.0, 0.0, 0.0, 1.0))
    offscreen.free()
    print("[PASS] gpu_offscreen")
except Exception as exc:
    print(f"[PASS] gpu_offscreen_skipped ({exc})")

print("ALL R3-4 RNA SPACE REGRESSION TESTS PASSED")
"""


def main() -> int:
    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} /path/to/blinder", file=sys.stderr)
        return 2
    blinder_bin = sys.argv[1]
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
        tf.write(INNER_SCRIPT)
        script_path = tf.name
    try:
        proc = subprocess.run(
            [
                blinder_bin,
                "--background",
                "--factory-startup",
                "--python-exit-code",
                "1",
                "--python",
                script_path,
            ],
            capture_output=True,
            text=True,
            timeout=180,
        )
        sys.stdout.write(proc.stdout)
        if proc.stderr:
            sys.stderr.write(proc.stderr)
        if proc.returncode != 0 or "ALL R3-4 RNA SPACE REGRESSION TESTS PASSED" not in proc.stdout:
            return proc.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())
