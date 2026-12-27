#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""R3-10 regression: GUI-only bl_operators are gone and protected ops remain.

Startup registration succeeds, AddPresetBase imports, and scriptable UV,
align, rigid-body, and image-plane operators stay registered. Cycles, glTF,
USD, soft body, and rigid body still run.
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

bpy.ops.wm.read_factory_settings(use_empty=True)
assert AddPresetBase is not None
print("[PASS] startup_and_presets")

for op_path in (
    "uv.lightmap_pack",
    "uv.follow_active_quads",
    "uv.align_rotation",
    "uv.randomize_uv_transform",
    "object.align",
    "rigidbody.object_settings_copy",
    "rigidbody.bake_to_keyframes",
    "rigidbody.connect",
    "image.import_as_mesh_planes",
    "wm.properties_add",
    "wm.properties_remove",
    "nla.bake",
):
    mod, name = op_path.split(".", 1)
    op = getattr(getattr(bpy.ops, mod), name)
    assert op.get_rna_type() is not None, op_path
print("[PASS] protected_ops_registered")

bpy.ops.mesh.primitive_cube_add(size=1.0)
cube = bpy.context.active_object
bpy.ops.wm.properties_add(data_path="object")
assert "prop" in cube
print("[PASS] properties_add")

for gone in (
    "wm.url_open",
    "wm.toolbar",
    "wm.batch_rename",
    "object.copy_global_transform",
    "node.swap_node",
):
    mod, name = gone.split(".", 1)
    try:
        getattr(getattr(bpy.ops, mod), name).get_rna_type()
    except (AttributeError, KeyError):
        continue
    raise AssertionError(f"{gone} is still registered")
print("[PASS] gui_ops_absent")

# Soft body and rigid body smoke.
bpy.ops.mesh.primitive_cube_add(size=1.0)
cube = bpy.context.active_object
bpy.ops.object.modifier_add(type="SOFT_BODY")
assert cube.modifiers[-1].type == "SOFT_BODY"
bpy.ops.rigidbody.object_add(type="ACTIVE")
assert cube.rigid_body is not None
print("[PASS] softbody_rigidbody")

bpy.ops.object.camera_add(location=(0.0, -4.0, 2.0))
bpy.context.scene.camera = bpy.context.active_object
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 1
scene.render.resolution_x = 16
scene.render.resolution_y = 16
bpy.ops.render.render(write_still=False)
print("[PASS] cycles")

with tempfile.TemporaryDirectory() as td:
    glb = os.path.join(td, "r3_ops.glb")
    bpy.ops.export_scene.gltf(filepath=glb, export_format="GLB")
    assert os.path.isfile(glb) and os.path.getsize(glb) > 50
    usd = os.path.join(td, "r3_ops.usda")
    bpy.ops.wm.usd_export(filepath=usd)
    assert os.path.isfile(usd) and os.path.getsize(usd) > 20
print("[PASS] gltf_usd")

print("ALL R3-10 BL OPERATORS REGRESSION TESTS PASSED")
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
            or "ALL R3-10 BL OPERATORS REGRESSION TESTS PASSED" not in proc.stdout
        ):
            return proc.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())
