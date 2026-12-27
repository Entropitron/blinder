#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""R3-5 regression: unimported Python modules are gone.

Imports blinder, bpy_extras, and addon_utils, then roundtrips glTF and renders
with Cycles.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

REMOVED = [
    "scripts/modules/_rna_info.py",
    "scripts/modules/bpy_extras/mesh_utils.py",
    "scripts/modules/bpy_extras/view3d_utils.py",
    "scripts/modules/bpy_extras/asset_utils.py",
    "scripts/modules/bpy_extras/id_map_utils.py",
    "scripts/modules/gpu_extras",
    "scripts/modules/_bpy_internal/filesystem/locking.py",
]

INNER_SCRIPT = r"""
import os
import tempfile
import addon_utils
import blinder as bpy
import bpy_extras

assert "mesh_utils" not in bpy_extras.__all__
assert "view3d_utils" not in bpy_extras.__all__
assert "asset_utils" not in bpy_extras.__all__
assert "id_map_utils" not in bpy_extras.__all__
assert hasattr(bpy_extras, "anim_utils") or "anim_utils" in bpy_extras.__all__
print("[PASS] imports")

# Kept internal modules still import.
import _bpy_internal.addons.cli  # noqa: F401
import nodeitems_utils  # noqa: F401
print("[PASS] kept_modules")

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=1.0)
with tempfile.TemporaryDirectory() as td:
    glb_path = os.path.join(td, "r3_py.glb")
    bpy.ops.export_scene.gltf(filepath=glb_path, export_format="GLB")
    assert os.path.isfile(glb_path) and os.path.getsize(glb_path) > 50
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=glb_path)
    assert any(obj.type == "MESH" for obj in bpy.data.objects)
print("[PASS] gltf_roundtrip")

scene = bpy.context.scene
cam_data = bpy.data.cameras.new("Cam")
cam_obj = bpy.data.objects.new("Cam", cam_data)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj
cam_obj.location = (0.0, -4.0, 1.0)
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 1
scene.render.resolution_x = 16
scene.render.resolution_y = 16
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
with tempfile.TemporaryDirectory() as td:
    out_path = os.path.join(td, "r3_py.png")
    scene.render.filepath = out_path
    bpy.ops.render.render(write_still=True)
    assert os.path.isfile(out_path) and os.path.getsize(out_path) > 50
print("[PASS] cycles_render")

print("ALL R3-5 PYTHON MODULES REGRESSION TESTS PASSED")
"""


def main() -> int:
    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} /path/to/blinder", file=sys.stderr)
        return 2
    for rel in REMOVED:
        path = os.path.join(REPO_ROOT, rel)
        if os.path.exists(path):
            print(f"Error: {rel} still exists", file=sys.stderr)
            return 1
    print("[PASS] removed_modules_absent")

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
            or "ALL R3-5 PYTHON MODULES REGRESSION TESTS PASSED" not in proc.stdout
        ):
            return proc.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())
