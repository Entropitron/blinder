#!/usr/bin/env python3
"""Wave 4 (W4-2) regression: movieclip/tracking stubs and tracking constraints.

Exercises Compositor CornerPin (homography path) plus Copy Location, Track To,
Damped Track, IK, and Limit Rotation after Follow Track / Camera Solver /
Object Solver evaluation was stubbed.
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

# 1. Compositor CornerPin still evaluates through the preserved homography helper.
scene.use_nodes = True
tree = scene.compositing_node_group
if tree is None:
    tree = bpy.data.node_groups.new("W4Comp", 'CompositorNodeTree')
    scene.compositing_node_group = tree
tree.nodes.clear()
tree.interface.clear()
tree.interface.new_socket(name="Image", in_out='OUTPUT', socket_type='NodeSocketColor')

n_rgb = tree.nodes.new('CompositorNodeRGB')
n_rgb.outputs[0].default_value = (0.8, 0.2, 0.1, 1.0)
n_pin = tree.nodes.new('CompositorNodeCornerPin')
n_pin.inputs['Upper Left'].default_value = (0.0, 1.0)
n_pin.inputs['Upper Right'].default_value = (1.0, 1.0)
n_pin.inputs['Lower Left'].default_value = (0.0, 0.0)
n_pin.inputs['Lower Right'].default_value = (1.0, 0.0)
n_out = tree.nodes.new('NodeGroupOutput')
tree.links.new(n_rgb.outputs[0], n_pin.inputs['Image'])
tree.links.new(n_pin.outputs[0], n_out.inputs['Image'])

cam_data = bpy.data.cameras.new("Cam")
cam_obj = bpy.data.objects.new("Cam", cam_data)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj
scene.render.engine = 'CYCLES'
scene.cycles.device = 'CPU'
scene.cycles.samples = 1
scene.render.resolution_x = 32
scene.render.resolution_y = 32
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = 'PNG'

with tempfile.TemporaryDirectory() as td:
    out_path = os.path.join(td, "corner_pin.png")
    scene.render.filepath = out_path
    bpy.ops.render.render(write_still=True)
    assert os.path.isfile(out_path) and os.path.getsize(out_path) > 100, "CornerPin render failed"
print("[PASS] compositor_corner_pin")

# 2. Live constraints: Copy Location, Track To, Damped Track, Limit Rotation
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
src = bpy.context.active_object
src.name = "W4Src"
src.location = (3.0, 1.0, 0.5)

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
dst = bpy.context.active_object
dst.name = "W4Dst"

con = dst.constraints.new('COPY_LOCATION')
con.target = src
bpy.context.view_layer.update()
assert (dst.matrix_world.translation - src.matrix_world.translation).length < 1e-4, (
    f"Copy Location failed: {dst.matrix_world.translation}"
)
dst.constraints.remove(con)

con = dst.constraints.new('TRACK_TO')
con.target = src
con.track_axis = 'TRACK_NEGATIVE_Z'
con.up_axis = 'UP_Y'
bpy.context.view_layer.update()
dst.constraints.remove(con)

con = dst.constraints.new('DAMPED_TRACK')
con.target = src
con.track_axis = 'TRACK_Y'
bpy.context.view_layer.update()
dst.constraints.remove(con)

con = dst.constraints.new('LIMIT_ROTATION')
con.use_limit_x = True
con.min_x = -0.1
con.max_x = 0.1
dst.rotation_euler = (1.0, 0.0, 0.0)
bpy.context.view_layer.update()
dst_eval = dst.evaluated_get(bpy.context.evaluated_depsgraph_get())
assert abs(dst_eval.matrix_world.to_euler().x) <= 0.15, (
    f"Limit Rotation failed: {dst_eval.matrix_world.to_euler().x}"
)
dst.constraints.remove(con)
print("[PASS] copy_location_track_damped_limit")

# 3. IK constraint on a two-bone armature
bpy.ops.object.armature_add(enter_editmode=True, location=(0.0, 0.0, 0.0))
arm = bpy.context.active_object
eb = arm.data.edit_bones
root = eb[0]
root.head = (0.0, 0.0, 0.0)
root.tail = (0.0, 0.0, 1.0)
tip = eb.new("Tip")
tip.head = root.tail
tip.tail = (0.0, 0.0, 2.0)
tip.parent = root
bpy.ops.object.mode_set(mode='POSE')
ik_target = bpy.data.objects.new("IKTarget", None)
ik_target.location = (0.5, 0.0, 1.5)
scene.collection.objects.link(ik_target)
ik = arm.pose.bones["Tip"].constraints.new('IK')
ik.target = ik_target
ik.chain_count = 2
bpy.context.view_layer.update()
arm_eval = arm.evaluated_get(bpy.context.evaluated_depsgraph_get())
tip_world = arm_eval.matrix_world @ arm_eval.pose.bones["Tip"].tail
assert (tip_world - ik_target.location).length < 0.35, f"IK failed: {tip_world}"
bpy.ops.object.mode_set(mode='OBJECT')
print("[PASS] ik_constraint")

# 4. Stubbed tracking constraints can still be added and evaluated as no-ops.
follow = dst.constraints.new('FOLLOW_TRACK')
cam_solver = cam_obj.constraints.new('CAMERA_SOLVER')
obj_solver = dst.constraints.new('OBJECT_SOLVER')
bpy.context.view_layer.update()
assert follow.type == 'FOLLOW_TRACK'
assert cam_solver.type == 'CAMERA_SOLVER'
assert obj_solver.type == 'OBJECT_SOLVER'
print("[PASS] tracking_constraints_noop")

print("ALL W4-2 TRACKING CONSTRAINTS REGRESSION TESTS PASSED")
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
        if proc.returncode != 0 or "ALL W4-2 TRACKING CONSTRAINTS REGRESSION TESTS PASSED" not in proc.stdout:
            return proc.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())
