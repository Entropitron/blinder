#!/usr/bin/env python3
"""Wave 3 (W3-4) regression test: dead #ifdef stripping cleanup.

Exercises:
- Cycles CPU render with surface shader + volume shader (Principled Volume / Volume Scatter)
- Compositor node tree render
- Scene RNA properties (render, cycles, world, view_settings, unit_settings, frame range)
- Blinder file and path operations (save/open .blend, bpy.path.*, resource paths, tempdir)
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

# 1. Scene RNA properties check
scene.frame_start = 1
scene.frame_end = 24
scene.frame_set(5)
assert scene.frame_current == 5
assert scene.render.engine in {'CYCLES', 'BLENDER_EEVEE', 'BLENDER_WORKBENCH'}
scene.render.engine = 'CYCLES'
scene.cycles.device = 'CPU'
scene.cycles.samples = 8
scene.cycles.max_bounces = 4
scene.cycles.volume_bounces = 2
scene.view_settings.view_transform = 'AgX'
scene.unit_settings.system = 'METRIC'
assert scene.unit_settings.scale_length > 0.0
print("[PASS] scene_rna_properties")

# 2. File and path ops (bpy.path.*, resource paths, .blend save/open roundtrip)
assert bpy.path.clean_name("foo/bar:baz*qux") == "foo_bar_baz_qux"
assert os.path.isdir(bpy.utils.resource_path('LOCAL'))
assert bpy.app.tempdir is not None and len(bpy.app.tempdir) > 0

with tempfile.TemporaryDirectory() as td:
    blend_path = os.path.join(td, "w3_ifdefs_test.blend")
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0))
    cube = bpy.context.active_object
    cube.name = "W3IfdefCube"

    # Surface + Volume shader material on cube
    mat = bpy.data.materials.new("W3VolumeMat")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out_node = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (0.2, 0.6, 0.9, 1.0)
    bsdf.inputs["Alpha"].default_value = 0.4
    vol = nt.nodes.new("ShaderNodeVolumePrincipled")
    vol.inputs["Color"].default_value = (0.9, 0.4, 0.2, 1.0)
    vol.inputs["Density"].default_value = 1.5
    vol.inputs["Emission Strength"].default_value = 0.5
    vol.inputs["Emission Color"].default_value = (1.0, 0.5, 0.1, 1.0)
    nt.links.new(bsdf.outputs["BSDF"], out_node.inputs["Surface"])
    nt.links.new(vol.outputs["Volume"], out_node.inputs["Volume"])
    cube.data.materials.append(mat)

    # Save & reopen .blend
    bpy.ops.wm.save_as_mainfile(filepath=blend_path)
    assert os.path.isfile(blend_path) and os.path.getsize(blend_path) > 1024
    rel = bpy.path.relpath(os.path.join(td, "sub", "tex.png"), start=td)
    assert rel.startswith("//"), f"Expected relative path starting with //, got {rel}"
    abs_p = bpy.path.abspath(rel, start=td)
    assert abs_p.endswith(os.path.join("sub", "tex.png")), f"Unexpected abspath: {abs_p}"

    bpy.ops.wm.open_mainfile(filepath=blend_path)
    scene = bpy.context.scene
    assert "W3IfdefCube" in bpy.data.objects
    print(f"[PASS] file_and_path_ops (.blend={os.path.getsize(blend_path)}B)")

    # 3. Cycles CPU render with surface + volume shader AND Compositor post-process
    world = bpy.data.worlds.new("W3World")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.15, 0.2, 0.3, 1.0)
        bg.inputs["Strength"].default_value = 1.0
    scene.world = world

    light_data = bpy.data.lights.new("Key", type='POINT')
    light_data.energy = 300.0
    light_obj = bpy.data.objects.new("Key", light_data)
    light_obj.location = (3.0, -3.0, 4.0)
    scene.collection.objects.link(light_obj)

    cam_data = bpy.data.cameras.new("Cam")
    cam_obj = bpy.data.objects.new("Cam", cam_data)
    cam_obj.location = (4.0, -4.0, 3.0)
    cam_obj.rotation_euler = (1.1, 0.0, 0.785)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    # Compositor node tree
    tree = bpy.data.node_groups.new("W3IfdefComp", 'CompositorNodeTree')
    scene.compositing_node_group = tree
    tree.interface.new_socket(name="Image", in_out='OUTPUT', socket_type='NodeSocketColor')
    n_rl = tree.nodes.new('CompositorNodeRLayers')
    n_bc = tree.nodes.new('CompositorNodeBrightContrast')
    n_bc.inputs['Bright'].default_value = 0.05
    n_out = tree.nodes.new('NodeGroupOutput')
    tree.links.new(n_rl.outputs['Image'], n_bc.inputs['Image'])
    tree.links.new(n_bc.outputs['Image'], n_out.inputs['Image'])

    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 8
    scene.render.resolution_x = 64
    scene.render.resolution_y = 64
    scene.render.resolution_percentage = 100
    scene.render.use_compositing = True
    scene.render.image_settings.file_format = 'PNG'

    out_png = os.path.join(td, "w3_ifdefs_render.png")
    scene.render.filepath = out_png
    bpy.ops.render.render(write_still=True)
    assert os.path.isfile(out_png) and os.path.getsize(out_png) > 200
    img = bpy.data.images.load(out_png)
    px = list(img.pixels)
    max_val = max(px[0::4] + px[1::4] + px[2::4])
    assert max_val > 0.05, f"Rendered image is completely dark: max={max_val}"
    print(f"[PASS] cycles_volume_and_compositor_render ({os.path.getsize(out_png)}B, max={max_val:.3f})")

print("ALL W3-4 IFDEFS REGRESSION TESTS PASSED")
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
        if proc.returncode != 0 or "ALL W3-4 IFDEFS REGRESSION TESTS PASSED" not in proc.stdout:
            return proc.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())
