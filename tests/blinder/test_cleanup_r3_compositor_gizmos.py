#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""R3-6 regression: compositor CornerPin, Mask, and Glare still evaluate."""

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
scene.use_nodes = True
tree = scene.compositing_node_group
if tree is None:
    tree = bpy.data.node_groups.new("R3Comp", "CompositorNodeTree")
    scene.compositing_node_group = tree

def fresh_tree():
    tree.nodes.clear()
    tree.interface.clear()
    tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    out = tree.nodes.new("NodeGroupOutput")
    return out

cam_data = bpy.data.cameras.new("Cam")
cam_obj = bpy.data.objects.new("Cam", cam_data)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 1
scene.render.resolution_x = 32
scene.render.resolution_y = 32
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"

def render_png(name):
    with tempfile.TemporaryDirectory() as td:
        out_path = os.path.join(td, name)
        scene.render.filepath = out_path
        bpy.ops.render.render(write_still=True)
        assert os.path.isfile(out_path) and os.path.getsize(out_path) > 100, name
        img = bpy.data.images.load(out_path)
        pixels = list(img.pixels)
        bpy.data.images.remove(img)
        return pixels

# CornerPin
n_out = fresh_tree()
n_rgb = tree.nodes.new("CompositorNodeRGB")
n_rgb.outputs[0].default_value = (0.8, 0.2, 0.1, 1.0)
n_pin = tree.nodes.new("CompositorNodeCornerPin")
n_pin.inputs["Upper Left"].default_value = (0.0, 1.0)
n_pin.inputs["Upper Right"].default_value = (1.0, 1.0)
n_pin.inputs["Lower Left"].default_value = (0.0, 0.0)
n_pin.inputs["Lower Right"].default_value = (1.0, 0.0)
tree.links.new(n_rgb.outputs[0], n_pin.inputs["Image"])
tree.links.new(n_pin.outputs[0], n_out.inputs["Image"])
px = render_png("corner_pin.png")
assert px[0] > 0.5, px[0]
print("[PASS] compositor_corner_pin")

# Mask
mask = bpy.data.masks.new(name="R3Mask")
layer = mask.layers.new(name="Layer")
spline = layer.splines.new()
spline.use_cyclic = True
spline.points.add(3)
coords = [(0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8)]
for pt, (x, y) in zip(spline.points, coords):
    pt.co = (x, y)
    pt.handle_left = (x, y)
    pt.handle_right = (x, y)
n_out = fresh_tree()
n_mask = tree.nodes.new("CompositorNodeMask")
n_mask.mask = mask
n_mask.inputs["Size Source"].default_value = "Fixed"
n_mask.inputs["Size X"].default_value = 32
n_mask.inputs["Size Y"].default_value = 32
tree.links.new(n_mask.outputs["Mask"], n_out.inputs["Image"])
px = render_png("mask.png")
corner_r = px[0]
center_r = px[(16 * 32 + 16) * 4]
assert center_r > 0.5 and corner_r < 0.1, (corner_r, center_r)
print("[PASS] compositor_mask")

# Glare
n_out = fresh_tree()
n_rgb = tree.nodes.new("CompositorNodeRGB")
n_rgb.outputs[0].default_value = (1.0, 1.0, 1.0, 1.0)
n_glare = tree.nodes.new("CompositorNodeGlare")
tree.links.new(n_rgb.outputs[0], n_glare.inputs["Image"])
tree.links.new(n_glare.outputs[0], n_out.inputs["Image"])
px = render_png("glare.png")
assert max(px[0:3]) > 0.1, px[0:3]
print("[PASS] compositor_glare")

print("ALL R3-6 COMPOSITOR GIZMOS REGRESSION TESTS PASSED")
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
            or "ALL R3-6 COMPOSITOR GIZMOS REGRESSION TESTS PASSED" not in proc.stdout
        ):
            return proc.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())
