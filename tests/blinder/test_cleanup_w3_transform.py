#!/usr/bin/env python3
"""Wave 3 (W3-3) regression test: transform converters cleanup.

Exercises:
- Object-mode and Mesh Edit-mode transforms (translate, rotate, resize)
- Armature Edit-mode and Pose-mode bone transforms
- Mesh UV data transform / edit integrity
- Transform orientations (create_orientation, select_orientation, delete_orientation)
- Mask datablock + CompositorNodeMask evaluation in a Cycles/Compositor render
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
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

# 1. Object-mode transform (translate, rotate, resize)
bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0))
cube = bpy.context.active_object
assert cube is not None and cube.type == 'MESH'
cube.select_set(True)

bpy.ops.transform.translate(value=(1.5, -2.0, 0.5))
assert (cube.location - Vector((1.5, -2.0, 0.5))).length < 1e-4, f"Object translate failed: {cube.location}"

bpy.ops.transform.resize(value=(2.0, 1.0, 0.5))
assert (cube.scale - Vector((2.0, 1.0, 0.5))).length < 1e-4, f"Object resize failed: {cube.scale}"

bpy.ops.transform.rotate(value=math.pi / 2.0, orient_axis='Z')
assert abs(cube.rotation_euler.z - math.pi / 2.0) < 1e-3, f"Object rotate failed: {cube.rotation_euler}"
print("[PASS] object_transforms")

# 2. Mesh Edit-mode transform + UV coordinates check
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.transform.translate(value=(0.0, 0.0, 3.0))
bpy.ops.object.mode_set(mode='OBJECT')

z_coords = [v.co.z for v in cube.data.vertices]
# Cube local scale is 0.5 on Z; world Z shift of +3.0 -> local Z shift of +6.0
assert min(z_coords) > 4.0, f"Edit-mode mesh translate did not move vertices: {z_coords}"
assert len(cube.data.uv_layers) > 0, "Expected default UV layer on primitive cube"
uv_layer = cube.data.uv_layers.active
orig_uv0 = uv_layer.data[0].uv.copy()
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.uv.smart_project()
bpy.ops.object.mode_set(mode='OBJECT')
assert len(cube.data.uv_layers.active.data) == len(cube.data.loops)
print("[PASS] mesh_edit_and_uv_transforms")

# 3. Custom Transform Orientation (create_orientation / select_orientation)
bpy.ops.object.select_all(action='DESELECT')
cube.select_set(True)
bpy.context.view_layer.objects.active = cube
bpy.ops.transform.create_orientation(name="W3TestOrient", use=False, overwrite=True)
bpy.ops.transform.select_orientation(orientation='W3TestOrient')
slot = scene.transform_orientation_slots[0]
assert slot.custom_orientation is not None and slot.custom_orientation.name == "W3TestOrient", (
    f"Custom orientation not active: {slot.custom_orientation}"
)
bpy.ops.transform.select_orientation(orientation='GLOBAL')
assert slot.type == 'GLOBAL', f"Expected GLOBAL orientation, got {slot.type}"
bpy.ops.transform.select_orientation(orientation='W3TestOrient')
assert slot.custom_orientation is not None and slot.custom_orientation.name == "W3TestOrient"
bpy.ops.transform.delete_orientation()
print("[PASS] transform_orientations")

# 4. Armature Edit-mode & Pose-mode transforms
bpy.ops.object.armature_add(enter_editmode=True, location=(0.0, 0.0, 0.0))
arm_obj = bpy.context.active_object
assert arm_obj is not None and arm_obj.type == 'ARMATURE'
bpy.ops.armature.select_all(action='SELECT')
bpy.ops.transform.translate(value=(0.0, 2.0, 0.0))
bpy.ops.object.mode_set(mode='POSE')
bpy.ops.pose.select_all(action='SELECT')
pbone = arm_obj.pose.bones[0]
bpy.ops.transform.translate(value=(0.5, 0.0, 1.0))
assert pbone.location.length > 0.5, f"Pose bone translate failed: {pbone.location}"
bpy.ops.object.mode_set(mode='OBJECT')
assert abs(arm_obj.data.bones[0].head_local.y - 2.0) < 1e-4, (
    f"Edit armature translate failed: {arm_obj.data.bones[0].head_local}"
)
print("[PASS] armature_edit_and_pose_transforms")

# 5. Mask datablock + CompositorNodeMask evaluation
mask = bpy.data.masks.new(name="W3TestMask")
layer = mask.layers.new(name="Layer")
spline = layer.splines.new()
spline.use_cyclic = True
spline.points.add(3)
coords = [(0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8)]
for pt, (x, y) in zip(spline.points, coords):
    pt.co = (x, y)
    pt.handle_left = (x, y)
    pt.handle_right = (x, y)

scene.use_nodes = True
tree = scene.compositing_node_group
if tree is None:
    tree = bpy.data.node_groups.new("W3Comp", 'CompositorNodeTree')
    scene.compositing_node_group = tree
tree.nodes.clear()
tree.interface.clear()
tree.interface.new_socket(name="Image", in_out='OUTPUT', socket_type='NodeSocketColor')

n_mask = tree.nodes.new('CompositorNodeMask')
n_mask.mask = mask
n_mask.inputs['Size Source'].default_value = 'Fixed'
n_mask.inputs['Size X'].default_value = 64
n_mask.inputs['Size Y'].default_value = 64

n_out = tree.nodes.new('NodeGroupOutput')
tree.links.new(n_mask.outputs['Mask'], n_out.inputs['Image'])

cam_data = bpy.data.cameras.new("Cam")
cam_obj = bpy.data.objects.new("Cam", cam_data)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj

scene.render.engine = 'CYCLES'
scene.cycles.device = 'CPU'
scene.cycles.samples = 1
scene.render.resolution_x = 64
scene.render.resolution_y = 64
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = 'PNG'

with tempfile.TemporaryDirectory() as td:
    out_path = os.path.join(td, "mask_comp.png")
    scene.render.filepath = out_path
    bpy.ops.render.render(write_still=True)
    assert os.path.isfile(out_path) and os.path.getsize(out_path) > 100, "Mask compositor render failed"
    img = bpy.data.images.load(out_path)
    px = list(img.pixels)
    # Center pixel (32, 32) should be inside the mask (~1.0), corner (0, 0) outside (~0.0)
    corner_r = px[0]
    center_idx = (32 * 64 + 32) * 4
    center_r = px[center_idx]
    assert center_r > 0.5 and corner_r < 0.1, (
        f"CompositorNodeMask did not evaluate properly: corner={corner_r}, center={center_r}"
    )
    print(f"[PASS] compositor_node_mask (corner={corner_r:.3f}, center={center_r:.3f})")

print("ALL W3-3 TRANSFORM REGRESSION TESTS PASSED")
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
        if proc.returncode != 0 or "ALL W3-3 TRANSFORM REGRESSION TESTS PASSED" not in proc.stdout:
            return proc.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())
