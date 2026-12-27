#!/usr/bin/env python3
"""Wave 4 (W4-3) regression: library-override stubs and 5.0-5.3 versioning trim.

Exercises factory startup, .blend save/open, undo/redo, and USD/glTF export+import.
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

# 1. Factory startup / startup.blend load
bpy.ops.wm.read_factory_settings(use_empty=False)
assert bpy.context.scene is not None
assert bpy.context.workspace is not None
print("[PASS] startup_blend")

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
bpy.ops.mesh.primitive_cube_add(size=2.0, location=(1.0, 2.0, 3.0))
cube = bpy.context.active_object
cube.name = "W4BlendCube"

# 2. Undo / redo
cube.location = (4.0, 5.0, 6.0)
bpy.ops.ed.undo_push(message="W4 move")
cube.location = (7.0, 8.0, 9.0)
bpy.ops.ed.undo_push(message="W4 move 2")
bpy.ops.ed.undo()
cube = bpy.data.objects.get("W4BlendCube")
assert cube is not None and abs(cube.location.x - 4.0) < 1e-4, f"Undo failed: {getattr(cube, 'location', None)}"
bpy.ops.ed.redo()
cube = bpy.data.objects.get("W4BlendCube")
assert cube is not None and abs(cube.location.x - 7.0) < 1e-4, f"Redo failed: {getattr(cube, 'location', None)}"
print("[PASS] undo_redo")

# 3. .blend save / open
with tempfile.TemporaryDirectory() as td:
    blend_path = os.path.join(td, "w4_lifecycle.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend_path)
    assert os.path.isfile(blend_path) and os.path.getsize(blend_path) > 100
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.open_mainfile(filepath=blend_path)
    loaded = bpy.data.objects.get("W4BlendCube")
    assert loaded is not None, "Saved cube missing after open"
    assert abs(loaded.location.x - 7.0) < 1e-4, f"Open location {loaded.location}"
    print("[PASS] blend_save_open")

    # 4. USD export + import
    usd_path = os.path.join(td, "w4_lifecycle.usd")
    bpy.ops.wm.usd_export(filepath=usd_path)
    assert os.path.isfile(usd_path) and os.path.getsize(usd_path) > 50
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.usd_import(filepath=usd_path)
    assert any(obj.type == 'MESH' for obj in bpy.data.objects), "USD import produced no mesh"
    print("[PASS] usd_export_import")

    # 5. glTF export + import
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    glb_path = os.path.join(td, "w4_lifecycle.glb")
    bpy.ops.export_scene.gltf(filepath=glb_path, export_format='GLB')
    assert os.path.isfile(glb_path) and os.path.getsize(glb_path) > 50
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=glb_path)
    assert any(obj.type == 'MESH' for obj in bpy.data.objects), "glTF import produced no mesh"
    print("[PASS] gltf_export_import")

print("ALL W4-3 BLEND LIFECYCLE REGRESSION TESTS PASSED")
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
        if proc.returncode != 0 or "ALL W4-3 BLEND LIFECYCLE REGRESSION TESTS PASSED" not in proc.stdout:
            return proc.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())
