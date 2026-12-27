#!/usr/bin/env python3
"""Wave 4 (W4-1) regression: linestyle/annotation stubs and Graph/NLA transform removal.

Exercises animation keyframe/fcurve/action/NLA evaluation, shader node trees,
and a Cycles render after the Graph/NLA transform converters were stubbed.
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

# 1. Keyframes, F-Curves, Action, NLA evaluation
bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0))
cube = bpy.context.active_object
cube.name = "W4AnimCube"
cube.keyframe_insert(data_path="location", frame=1)
cube.location = (4.0, 0.0, 0.0)
cube.keyframe_insert(data_path="location", frame=11)
assert cube.animation_data is not None and cube.animation_data.action is not None
action = cube.animation_data.action
fcurves = list(action.fcurves) if hasattr(action, "fcurves") else []
if not fcurves and hasattr(action, "layers"):
    # Layered action API: collect channelbags if present.
    for layer in action.layers:
        for strip in getattr(layer, "strips", []):
            for bag in getattr(strip, "channelbags", []):
                fcurves.extend(list(bag.fcurves))
assert fcurves, "Expected F-Curves on the keyed cube action"
scene.frame_set(1)
assert abs(cube.location.x) < 1e-4, f"Frame 1 location {cube.location.x}"
scene.frame_set(11)
assert abs(cube.location.x - 4.0) < 1e-3, f"Frame 11 location {cube.location.x}"

track = cube.animation_data.nla_tracks.new()
track.name = "W4NLA"
strip = track.strips.new(action.name, 1, action)
assert strip is not None
scene.frame_set(6)
print(f"[PASS] animation_keyframe_fcurve_action_nla (x={cube.location.x:.3f})")

# 2. Shader node tree
mat = bpy.data.materials.new("W4Shader")
mat.use_nodes = True
nt = mat.node_tree
assert nt.nodes.get("Principled BSDF") is not None
assert nt.nodes.get("Material Output") is not None
cube.data.materials.append(mat)
print("[PASS] shader_node_tree")

# 3. Cycles render
world = bpy.data.worlds.new("W4World")
world.use_nodes = True
bg = world.node_tree.nodes.get("Background")
if bg:
    bg.inputs["Color"].default_value = (0.2, 0.2, 0.25, 1.0)
    bg.inputs["Strength"].default_value = 1.0
scene.world = world
light = bpy.data.lights.new("Key", type="POINT")
light.energy = 250.0
light_obj = bpy.data.objects.new("Key", light)
light_obj.location = (3.0, -3.0, 4.0)
scene.collection.objects.link(light_obj)
cam = bpy.data.cameras.new("Cam")
cam_obj = bpy.data.objects.new("Cam", cam)
cam_obj.location = (6.0, -6.0, 4.0)
cam_obj.rotation_euler = (1.1, 0.0, 0.8)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 8
scene.render.resolution_x = 64
scene.render.resolution_y = 64
scene.render.filepath = os.path.join(tempfile.gettempdir(), "w4_anim_linestyle.png")
bpy.ops.render.render(write_still=True)
assert os.path.isfile(scene.render.filepath) and os.path.getsize(scene.render.filepath) > 200
print(f"[PASS] cycles_render ({os.path.getsize(scene.render.filepath)}B)")

print("ALL W4-1 ANIM LINESTYLE REGRESSION TESTS PASSED")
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
            timeout=120,
        )
        sys.stdout.write(proc.stdout)
        if proc.stderr:
            sys.stderr.write(proc.stderr)
        if proc.returncode != 0 or "ALL W4-1 ANIM LINESTYLE REGRESSION TESTS PASSED" not in proc.stdout:
            return proc.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())
