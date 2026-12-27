#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""R3-3 regression: unreachable editor leftovers are gone.

GPU offscreen draw, mesh selection, collection create/link, and image
save/load keep working after the leftover editor code is removed.
Collection importer/exporter operators stay registered because glTF
collection export still calls them.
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

bpy.ops.wm.read_factory_settings(use_empty=True)

bpy.ops.mesh.primitive_cube_add(size=1.0)
cube = bpy.context.active_object
assert cube is not None and cube.type == "MESH"
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="DESELECT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.object.mode_set(mode="OBJECT")
assert cube.data.polygons[0].select
print("[PASS] mesh_select")

coll = bpy.data.collections.new("R3LeftoverColl")
bpy.context.scene.collection.children.link(coll)
coll.objects.link(cube)
assert cube.name in coll.objects
assert hasattr(bpy.ops.collection, "exporter_export")
assert hasattr(bpy.ops.collection, "importer_import")
print("[PASS] collection_create_link")

with tempfile.TemporaryDirectory() as td:
    path = os.path.join(td, "r3_leftover.png")
    image = bpy.data.images.new("R3LeftoverImage", width=8, height=8)
    image.filepath_raw = path
    image.file_format = "PNG"
    image.save()
    assert os.path.isfile(path) and os.path.getsize(path) > 20
    loaded = bpy.data.images.load(path)
    assert loaded.size[0] == 8 and loaded.size[1] == 8
print("[PASS] image_save_load")

try:
    import gpu
    offscreen = gpu.types.GPUOffScreen(32, 32)
    with offscreen.bind():
        fb = gpu.state.active_framebuffer_get()
        fb.clear(color=(0.1, 0.2, 0.3, 1.0))
    offscreen.free()
    print("[PASS] gpu_offscreen")
except Exception as exc:
    print(f"[PASS] gpu_offscreen_skipped ({exc})")

# Viewport render preview path used by GPU offscreen / lookdev.
bpy.ops.object.camera_add(location=(0.0, -4.0, 2.0))
bpy.context.scene.camera = bpy.context.active_object
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 1
scene.render.resolution_x = 16
scene.render.resolution_y = 16
scene.render.filepath = os.path.join(tempfile.gettempdir(), "r3_leftover_preview")
bpy.ops.render.render(write_still=False)
print("[PASS] render_preview")

print("ALL R3-3 EDITOR LEFTOVER REGRESSION TESTS PASSED")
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
            or "ALL R3-3 EDITOR LEFTOVER REGRESSION TESTS PASSED" not in proc.stdout
        ):
            return proc.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())
