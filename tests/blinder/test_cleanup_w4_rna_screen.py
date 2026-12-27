#!/usr/bin/env python3
"""Wave 4 (W4-4) regression: screen/workspace GUI trim.

Exercises startup screen/workspace loading, undo/redo, core preferences, and
the glTF add-on Panel/UIList path.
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
print("[PASS] startup_screen_workspace")

prefs = bpy.context.preferences
assert prefs is not None
assert hasattr(prefs, "addons")
addon = prefs.addons.get("io_scene_gltf2")
assert addon is not None, "glTF add-on missing from preferences"
print("[PASS] preferences_and_gltf_addon")

# glTF Panel / UIList types remain registered for the add-on.
assert hasattr(bpy.types, "UIList")
assert hasattr(bpy.types, "Panel")
print("[PASS] uilist_panel_types")

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
cube = bpy.context.active_object
cube.name = "W4ScreenCube"
cube.location = (2.0, 0.0, 0.0)
bpy.ops.ed.undo_push(message="W4 screen move")
cube.location = (5.0, 0.0, 0.0)
bpy.ops.ed.undo_push(message="W4 screen move 2")
bpy.ops.ed.undo()
cube = bpy.data.objects.get("W4ScreenCube")
assert cube is not None and abs(cube.location.x - 2.0) < 1e-4, f"Undo failed: {getattr(cube, 'location', None)}"
bpy.ops.ed.redo()
cube = bpy.data.objects.get("W4ScreenCube")
assert cube is not None and abs(cube.location.x - 5.0) < 1e-4, f"Redo failed: {getattr(cube, 'location', None)}"
print("[PASS] undo_redo")

with tempfile.TemporaryDirectory() as td:
    glb_path = os.path.join(td, "w4_rna_screen.glb")
    bpy.ops.export_scene.gltf(filepath=glb_path, export_format='GLB')
    assert os.path.isfile(glb_path) and os.path.getsize(glb_path) > 50
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=glb_path)
    assert any(obj.type == 'MESH' for obj in bpy.data.objects)
print("[PASS] gltf_roundtrip")

print("ALL W4-4 RNA SCREEN REGRESSION TESTS PASSED")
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
        if proc.returncode != 0 or "ALL W4-4 RNA SCREEN REGRESSION TESTS PASSED" not in proc.stdout:
            return proc.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())
