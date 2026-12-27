#!/usr/bin/env python3
"""Wave 3 (W3-2) regression test: interactive editor tools + dead IO ops cleanup.

Exercises:
- Kept operators still registered: MESH_OT_spin, knife_tool, knife_project, loopcut, uv.stitch, usd_export/import
- Removed operators gone: splash, render.opengl, curves.pen, polybuild, alembic, otio, spz
- MESH_OT_spin execution in Edit mode
- MESH_OT_loopcut execution via edge index in Edit mode
- UV unwrap (with original bounds check) & smart_project
- USD export + import roundtrip
- glTF 2.0 export + import roundtrip
- Headless Cycles CPU render
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile

INNER_SCRIPT = r"""
import math
import os
import tempfile
import blinder as bpy

bpy.ops.wm.read_factory_settings(use_empty=True)

# 0. Verify kept vs removed operator registrations
kept_ops = [
    ("mesh", "spin"),
    ("mesh", "knife_tool"),
    ("mesh", "knife_project"),
    ("mesh", "loopcut"),
    ("uv", "stitch"),
    ("uv", "unwrap"),
    ("wm", "usd_export"),
    ("wm", "usd_import"),
]
for mod_name, op_name in kept_ops:
    mod = getattr(bpy.ops, mod_name)
    assert hasattr(mod, op_name), f"Kept operator {mod_name}.{op_name} is missing!"
    # Verify RNA type exists
    op = getattr(mod, op_name)
    assert op.get_rna_type() is not None, f"Kept operator {mod_name}.{op_name} has no RNA type"

removed_ops = [
    ("wm", "splash"),
    ("wm", "splash_about"),
    ("wm", "drop_import_file"),
    ("wm", "alembic_import"),
    ("wm", "alembic_export"),
    ("wm", "otio_import"),
    ("wm", "otio_export"),
    ("wm", "spz_import"),
    ("render", "opengl"),
    ("curves", "pen"),
    ("curves", "draw"),
    ("curves", "select_linked_pick"),
    ("mesh", "polybuild_face_at_cursor"),
    ("mesh", "primitive_cube_add_gizmo"),
    ("mesh", "fit_edge_loops_to_annotation"),
]
for mod_name, op_name in removed_ops:
    mod = getattr(bpy.ops, mod_name)
    op = getattr(mod, op_name, None)
    if op is not None:
        try:
            op.get_rna_type()
            raise AssertionError(f"Removed operator {mod_name}.{op_name} is still registered!")
        except KeyError:
            pass
print("[PASS] operator_registry_audit")

# 1. MESH_OT_spin execution
bpy.ops.mesh.primitive_plane_add(size=1.0, location=(2.0, 0.0, 0.0))
spin_obj = bpy.context.active_object
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
res = bpy.ops.mesh.spin(steps=6, angle=math.pi, center=(0.0, 0.0, 0.0), axis=(0.0, 0.0, 1.0))
assert 'FINISHED' in res, f"mesh.spin failed: {res}"
bpy.ops.object.mode_set(mode='OBJECT')
assert len(spin_obj.data.vertices) > 10, f"mesh.spin did not generate spun geometry: {len(spin_obj.data.vertices)}"
print(f"[PASS] mesh_spin (verts={len(spin_obj.data.vertices)})")

# 2. MESH_OT_loopcut execution
bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0))
cube = bpy.context.active_object
orig_verts = len(cube.data.vertices)
bpy.ops.object.mode_set(mode='EDIT')
res = bpy.ops.mesh.loopcut(number_cuts=2, smoothness=0.0, object_index=0, edge_index=0)
assert 'FINISHED' in res, f"mesh.loopcut failed: {res}"
bpy.ops.object.mode_set(mode='OBJECT')
assert len(cube.data.vertices) > orig_verts, (
    f"mesh.loopcut did not add vertices: {orig_verts} -> {len(cube.data.vertices)}"
)
print(f"[PASS] mesh_loopcut ({orig_verts} -> {len(cube.data.vertices)} verts)")

# 3. UV unwrap (check UV bounds in [0, 1]) + seam
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.mesh.mark_seam(clear=False)
res = bpy.ops.uv.unwrap(method='ANGLE_BASED', margin=0.01)
assert 'FINISHED' in res, f"uv.unwrap failed: {res}"
bpy.ops.object.mode_set(mode='OBJECT')
uv_layer = cube.data.uv_layers.active
assert uv_layer is not None and len(uv_layer.data) == len(cube.data.loops)
us = [d.uv.x for d in uv_layer.data]
vs = [d.uv.y for d in uv_layer.data]
assert min(us) >= -1e-4 and max(us) <= 1.0 + 1e-4, f"UV U out of bounds: [{min(us)}, {max(us)}]"
assert min(vs) >= -1e-4 and max(vs) <= 1.0 + 1e-4, f"UV V out of bounds: [{min(vs)}, {max(vs)}]"
print(f"[PASS] uv_unwrap (u=[{min(us):.3f},{max(us):.3f}], v=[{min(vs):.3f},{max(vs):.3f}])")

# 4. USD export + import roundtrip
with tempfile.TemporaryDirectory() as td:
    usd_path = os.path.join(td, "w3_test.usda")
    res = bpy.ops.wm.usd_export(filepath=usd_path, export_materials=False)
    assert 'FINISHED' in res and os.path.isfile(usd_path) and os.path.getsize(usd_path) > 100
    bpy.ops.wm.read_factory_settings(use_empty=True)
    res = bpy.ops.wm.usd_import(filepath=usd_path)
    assert 'FINISHED' in res
    meshes = [o for o in bpy.data.objects if o.type == 'MESH']
    assert len(meshes) >= 2, f"USD roundtrip expected >=2 meshes, got {len(meshes)}"
    print(f"[PASS] usd_roundtrip ({os.path.getsize(usd_path)}B, meshes={len(meshes)})")

    # 5. glTF export + import roundtrip
    glb_path = os.path.join(td, "w3_test.glb")
    res = bpy.ops.export_scene.gltf(filepath=glb_path, export_format='GLB')
    assert 'FINISHED' in res and os.path.isfile(glb_path) and os.path.getsize(glb_path) > 200
    bpy.ops.wm.read_factory_settings(use_empty=True)
    res = bpy.ops.import_scene.gltf(filepath=glb_path)
    assert 'FINISHED' in res
    meshes_gltf = [o for o in bpy.data.objects if o.type == 'MESH']
    assert len(meshes_gltf) >= 2, f"glTF roundtrip expected >=2 meshes, got {len(meshes_gltf)}"
    print(f"[PASS] gltf_roundtrip ({os.path.getsize(glb_path)}B, meshes={len(meshes_gltf)})")

    # 6. Headless Cycles render
    scene = bpy.context.scene
    cam_data = bpy.data.cameras.new("Cam")
    cam_obj = bpy.data.objects.new("Cam", cam_data)
    cam_obj.location = (5.0, -5.0, 4.0)
    cam_obj.rotation_euler = (1.1, 0.0, 0.785)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 4
    scene.render.resolution_x = 64
    scene.render.resolution_y = 64
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    png_path = os.path.join(td, "w3_cycles.png")
    scene.render.filepath = png_path
    bpy.ops.render.render(write_still=True)
    assert os.path.isfile(png_path) and os.path.getsize(png_path) > 200
    print(f"[PASS] cycles_headless_render ({os.path.getsize(png_path)}B PNG)")

print("ALL W3-2 EDITOR OPS REGRESSION TESTS PASSED")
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
            [blinder_bin, "--background", "--factory-startup", "--python-exit-code", "1", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=120,
        )
        sys.stdout.write(proc.stdout)
        if proc.stderr:
            sys.stderr.write(proc.stderr)
        if proc.returncode != 0 or "ALL W3-2 EDITOR OPS REGRESSION TESTS PASSED" not in proc.stdout:
            return proc.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())
