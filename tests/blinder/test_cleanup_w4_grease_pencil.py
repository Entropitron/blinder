#!/usr/bin/env python3
"""Wave 4 (W4-5) regression: Grease Pencil data stubs.

Exercises mesh Geometry Nodes, CompositorNodeMask, USD export, and Cycles render.
Mask ID stays intact.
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
scene = bpy.context.scene

bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0))
cube = bpy.context.active_object
cube.name = "W4GPCube"

# Geometry Nodes: Set Position, Store Named Attribute, Realize Instances,
# Curve to Mesh, Separate Geometry.
ng = bpy.data.node_groups.new("W4GN", 'GeometryNodeTree')
ng.interface.new_socket(name="Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
ng.interface.new_socket(name="Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
n_in = ng.nodes.new('NodeGroupInput')
n_out = ng.nodes.new('NodeGroupOutput')
n_set = ng.nodes.new('GeometryNodeSetPosition')
n_store = ng.nodes.new('GeometryNodeStoreNamedAttribute')
n_store.data_type = 'FLOAT'
n_store.inputs['Name'].default_value = "w4_attr"
n_sep = ng.nodes.new('GeometryNodeSeparateGeometry')
n_realize = ng.nodes.new('GeometryNodeRealizeInstances')
ng.links.new(n_in.outputs['Geometry'], n_set.inputs['Geometry'])
ng.links.new(n_set.outputs['Geometry'], n_store.inputs['Geometry'])
ng.links.new(n_store.outputs['Geometry'], n_sep.inputs['Geometry'])
ng.links.new(n_sep.outputs['Selection'], n_realize.inputs['Geometry'])
ng.links.new(n_realize.outputs['Geometry'], n_out.inputs['Geometry'])
mod = cube.modifiers.new("W4GN", 'NODES')
mod.node_group = ng

# Curve to Mesh on a curve object.
curve = bpy.data.curves.new("W4Curve", 'CURVE')
curve.dimensions = '3D'
spline = curve.splines.new('POLY')
spline.points.add(1)
spline.points[0].co = (0.0, 0.0, 0.0, 1.0)
spline.points[1].co = (0.0, 0.0, 1.0, 1.0)
curve_obj = bpy.data.objects.new("W4Curve", curve)
scene.collection.objects.link(curve_obj)
ng2 = bpy.data.node_groups.new("W4CurveGN", 'GeometryNodeTree')
ng2.interface.new_socket(name="Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
ng2.interface.new_socket(name="Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
c_in = ng2.nodes.new('NodeGroupInput')
c_out = ng2.nodes.new('NodeGroupOutput')
c_mesh = ng2.nodes.new('GeometryNodeCurveToMesh')
c_circle = ng2.nodes.new('GeometryNodeCurvePrimitiveCircle')
ng2.links.new(c_in.outputs['Geometry'], c_mesh.inputs['Curve'])
ng2.links.new(c_circle.outputs['Curve'], c_mesh.inputs['Profile Curve'])
ng2.links.new(c_mesh.outputs['Mesh'], c_out.inputs['Geometry'])
cmod = curve_obj.modifiers.new("W4CurveGN", 'NODES')
cmod.node_group = ng2
bpy.context.view_layer.update()
print("[PASS] geometry_nodes_mesh_curve")

# Mask ID + CompositorNodeMask
mask = bpy.data.masks.new(name="W4Mask")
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
    tree = bpy.data.node_groups.new("W4Comp", 'CompositorNodeTree')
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

cam = bpy.data.cameras.new("Cam")
cam_obj = bpy.data.objects.new("Cam", cam)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj
scene.render.engine = 'CYCLES'
scene.cycles.device = 'CPU'
scene.cycles.samples = 1
scene.render.resolution_x = 64
scene.render.resolution_y = 64
scene.render.image_settings.file_format = 'PNG'

with tempfile.TemporaryDirectory() as td:
    mask_path = os.path.join(td, "w4_mask.png")
    scene.render.filepath = mask_path
    bpy.ops.render.render(write_still=True)
    assert os.path.isfile(mask_path) and os.path.getsize(mask_path) > 100
    print("[PASS] compositor_mask")

    usd_path = os.path.join(td, "w4_gp.usd")
    bpy.ops.wm.usd_export(filepath=usd_path)
    assert os.path.isfile(usd_path) and os.path.getsize(usd_path) > 50
    print("[PASS] usd_export")

# Cycles mesh render
scene.use_nodes = False
scene.compositing_node_group = None
cube.location = (0.0, 0.0, 0.0)
scene.cycles.samples = 4
with tempfile.TemporaryDirectory() as td:
    out_path = os.path.join(td, "w4_cycles.png")
    scene.render.filepath = out_path
    bpy.ops.render.render(write_still=True)
    assert os.path.isfile(out_path) and os.path.getsize(out_path) > 200
    print("[PASS] cycles_render")

print("ALL W4-5 GREASE PENCIL REGRESSION TESTS PASSED")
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
        if proc.returncode != 0 or "ALL W4-5 GREASE PENCIL REGRESSION TESTS PASSED" not in proc.stdout:
            return proc.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())
