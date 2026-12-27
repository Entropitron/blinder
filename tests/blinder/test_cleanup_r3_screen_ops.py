#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""R3-2 regression: unregistered screen/workspace operator bodies are gone.

Factory startup still loads a workspace, screen, and areas. Undo/redo, frame
changes, and animation playback polls keep working. glTF and USD roundtrip.
Removed screen/workspace operator IDs stay unregistered.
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

bpy.ops.wm.read_factory_settings(use_empty=False)
assert bpy.context.workspace is not None
assert bpy.context.screen is not None
assert len(bpy.context.screen.areas) >= 1
print("[PASS] factory_startup_workspace_screen")

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
cube = bpy.context.active_object
cube.name = "R3ScreenCube"
cube.location = (2.0, 0.0, 0.0)
bpy.ops.ed.undo_push(message="R3 screen move")
cube.location = (5.0, 0.0, 0.0)
bpy.ops.ed.undo_push(message="R3 screen move 2")
bpy.ops.ed.undo()
cube = bpy.data.objects.get("R3ScreenCube")
assert cube is not None and abs(cube.location.x - 2.0) < 1e-4, getattr(cube, "location", None)
bpy.ops.ed.redo()
cube = bpy.data.objects.get("R3ScreenCube")
assert cube is not None and abs(cube.location.x - 5.0) < 1e-4, getattr(cube, "location", None)
print("[PASS] undo_redo")

scene = bpy.context.scene
scene.frame_set(7)
assert scene.frame_current == 7
bpy.ops.screen.frame_offset(delta=2)
assert scene.frame_current == 9
print("[PASS] frame_change")

assert bpy.ops.screen.animation_play.poll()
assert bpy.ops.screen.animation_cancel.poll()
print("[PASS] playback_poll")

removed = [
    ("screen", "actionzone"),
    ("screen", "area_swap"),
    ("screen", "area_dupli"),
    ("screen", "area_close"),
    ("screen", "area_move"),
    ("screen", "area_split"),
    ("screen", "area_join"),
    ("screen", "screen_set"),
    ("screen", "screen_full_area"),
    ("screen", "repeat_last"),
    ("screen", "userpref_show"),
    ("screen", "workspace_cycle"),
    ("workspace", "add"),
    ("workspace", "duplicate"),
    ("workspace", "delete"),
    ("workspace", "append_activate"),
]
for module, name in removed:
    op = getattr(getattr(bpy.ops, module), name)
    try:
        op.get_rna_type()
    except Exception:
        continue
    raise AssertionError(f"{module}.{name} is still registered")
print("[PASS] removed_operator_ids_absent")

with tempfile.TemporaryDirectory() as td:
    glb_path = os.path.join(td, "r3_screen.glb")
    usd_path = os.path.join(td, "r3_screen.usda")
    bpy.ops.export_scene.gltf(filepath=glb_path, export_format="GLB")
    assert os.path.isfile(glb_path) and os.path.getsize(glb_path) > 50
    bpy.ops.wm.usd_export(filepath=usd_path, export_materials=False)
    assert os.path.isfile(usd_path) and os.path.getsize(usd_path) > 50
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=glb_path)
    assert any(obj.type == "MESH" for obj in bpy.data.objects)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.usd_import(filepath=usd_path)
    assert any(obj.type == "MESH" for obj in bpy.data.objects)
print("[PASS] gltf_usd_roundtrip")

print("ALL R3-2 SCREEN OPS REGRESSION TESTS PASSED")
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
        if proc.returncode != 0 or "ALL R3-2 SCREEN OPS REGRESSION TESTS PASSED" not in proc.stdout:
            return proc.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())
