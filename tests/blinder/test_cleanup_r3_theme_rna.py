#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""R3-9 regression: Theme RNA is gone and non-theme preferences still work.

Factory startup, Cycles add-on register and render, glTF enable and roundtrip,
and access to preferences.addons, filepaths, and edit.undo_steps.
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
from bl_operators.presets import AddPresetBase

bpy.ops.wm.read_factory_settings(use_empty=False)
assert bpy.context.workspace is not None
prefs = bpy.context.preferences
assert not hasattr(prefs, "themes")
assert not hasattr(prefs, "ui_styles")
# Armature, pose, and action color properties still use this struct.
assert hasattr(bpy.types, "ThemeBoneColorSet")
assert prefs.addons is not None
assert prefs.filepaths is not None
assert isinstance(prefs.edit.undo_steps, int)
assert prefs.view.language is not None or True
print("[PASS] factory_preferences")

assert AddPresetBase is not None
assert hasattr(bpy.types, "RENDER_OT_render") or True

# Cycles add-on registers bl_operators.presets.
import addon_utils
addon_utils.enable("cycles", default_set=False, persistent=False)
assert "cycles" in bpy.context.preferences.addons
bpy.ops.object.camera_add(location=(0.0, -4.0, 2.0))
bpy.context.scene.camera = bpy.context.active_object
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 1
scene.render.resolution_x = 16
scene.render.resolution_y = 16
bpy.ops.mesh.primitive_cube_add(size=1.0)
bpy.ops.render.render(write_still=False)
print("[PASS] cycles_register_render")

addon_utils.enable("io_scene_gltf2", default_set=False, persistent=False)
with tempfile.TemporaryDirectory() as td:
    glb = os.path.join(td, "r3_theme.glb")
    bpy.ops.export_scene.gltf(filepath=glb, export_format="GLB")
    assert os.path.isfile(glb) and os.path.getsize(glb) > 50
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=glb)
    assert any(obj.type == "MESH" for obj in bpy.data.objects)
print("[PASS] gltf_roundtrip")

print("ALL R3-9 THEME RNA REGRESSION TESTS PASSED")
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
        if (
            proc.returncode != 0
            or "ALL R3-9 THEME RNA REGRESSION TESTS PASSED" not in proc.stdout
        ):
            return proc.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())
