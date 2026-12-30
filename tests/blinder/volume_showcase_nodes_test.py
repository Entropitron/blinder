#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mesh to Volume round trip, CPU volume render, and USD export.

Builds a volume from a cube, meshes it back with Volume to Mesh, checks the
mesh is closed and about the cube's size, renders the volume once on Cycles
CPU, and exports the meshed result to USD.

    python3 tests/blinder/volume_showcase_nodes_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path


SCRIPT = textwrap.dedent(
    """
    from pathlib import Path

    import blinder
    import numpy as np
    from blinder.node_allowlist import node_type_allowed
    from mathutils import Vector

    out_dir = Path(OUT_DIR)
    render_path = out_dir / "volume.png"
    usd_path = out_dir / "meshed.usda"

    showcase = (
        "GeometryNodeMeshToVolume",
        "GeometryNodeVolumeCube",
        "GeometryNodeMeshToSDFGrid",
        "GeometryNodeStoreNamedGrid",
        "GeometryNodeVolumeToMesh",
        "GeometryNodeGetNamedGrid",
        "GeometryNodeGridToMesh",
    )
    for name in showcase:
        assert node_type_allowed(name), name
        group = blinder.data.node_groups.new("reg_" + name, "GeometryNodeTree")
        node = group.nodes.new(name)
        assert node.bl_idname == name, node.bl_idname
        blinder.data.node_groups.remove(group)
    assert not node_type_allowed("GeometryNodeSDFGridFillet")
    assert not node_type_allowed("GeometryNodeSampleGrid")

    def cube_mesh(name):
        mesh = blinder.data.meshes.new(name)
        verts = [
            (-1.0, -1.0, -1.0),
            (1.0, -1.0, -1.0),
            (1.0, 1.0, -1.0),
            (-1.0, 1.0, -1.0),
            (-1.0, -1.0, 1.0),
            (1.0, -1.0, 1.0),
            (1.0, 1.0, 1.0),
            (-1.0, 1.0, 1.0),
        ]
        faces = [
            (0, 1, 2, 3),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        ]
        mesh.from_pydata(verts, [], faces)
        mesh.update()
        return mesh

    def geometry_group(name):
        group = blinder.data.node_groups.new(name, "GeometryNodeTree")
        group.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        group.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        return group, group.nodes.new("NodeGroupInput"), group.nodes.new("NodeGroupOutput")

    def assign(obj, group):
        modifier = obj.modifiers.new(group.name, "NODES")
        modifier.node_group = group
        blinder.context.view_layer.update()

    blinder.ops.wm.read_factory_settings(use_empty=True)
    scene = blinder.context.scene

    meshed = blinder.data.objects.new("MeshedVolume", cube_mesh("MeshedVolume"))
    scene.collection.objects.link(meshed)
    roundtrip, group_in, group_out = geometry_group("VolumeRoundtrip")
    mesh_to_volume = roundtrip.nodes.new("GeometryNodeMeshToVolume")
    mesh_to_volume.inputs["Resolution Mode"].default_value = "Size"
    mesh_to_volume.inputs["Voxel Size"].default_value = 0.15
    mesh_to_volume.inputs["Density"].default_value = 1.0
    volume_to_mesh = roundtrip.nodes.new("GeometryNodeVolumeToMesh")
    volume_to_mesh.inputs["Resolution Mode"].default_value = "Grid"
    volume_to_mesh.inputs["Threshold"].default_value = 0.1
    roundtrip.links.new(group_in.outputs["Geometry"], mesh_to_volume.inputs["Mesh"])
    roundtrip.links.new(mesh_to_volume.outputs["Volume"], volume_to_mesh.inputs["Volume"])
    roundtrip.links.new(volume_to_mesh.outputs["Mesh"], group_out.inputs["Geometry"])
    assign(meshed, roundtrip)

    evaluated = meshed.evaluated_get(blinder.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        assert len(mesh.polygons) > 0, "Volume to Mesh produced no faces"
        assert len(mesh.vertices) > 0, "Volume to Mesh produced no vertices"
        edge_faces = {}
        for polygon in mesh.polygons:
            corners = list(polygon.vertices)
            for index, start in enumerate(corners):
                end = corners[(index + 1) % len(corners)]
                key = (start, end) if start < end else (end, start)
                edge_faces[key] = edge_faces.get(key, 0) + 1
        open_edges = [edge for edge, count in edge_faces.items() if count != 2]
        assert not open_edges, f"meshed volume is open: {len(open_edges)} edges"
        coords = [vertex.co for vertex in mesh.vertices]
        spans = (
            max(co.x for co in coords) - min(co.x for co in coords),
            max(co.y for co in coords) - min(co.y for co in coords),
            max(co.z for co in coords) - min(co.z for co in coords),
        )
        for span in spans:
            assert 1.4 <= span <= 2.6, spans
        face_count = len(mesh.polygons)
    finally:
        evaluated.to_mesh_clear()

    volume_host = blinder.data.objects.new("CubeVolume", cube_mesh("CubeVolume"))
    scene.collection.objects.link(volume_host)
    volume_group, group_in, group_out = geometry_group("MeshToVolumeOnly")
    only_volume = volume_group.nodes.new("GeometryNodeMeshToVolume")
    only_volume.inputs["Resolution Mode"].default_value = "Size"
    only_volume.inputs["Voxel Size"].default_value = 0.15
    only_volume.inputs["Density"].default_value = 1.0
    volume_group.links.new(group_in.outputs["Geometry"], only_volume.inputs["Mesh"])
    volume_group.links.new(only_volume.outputs["Volume"], group_out.inputs["Geometry"])
    assign(volume_host, volume_group)

    depsgraph = blinder.context.evaluated_depsgraph_get()
    volume_grids = []
    for instance in depsgraph.object_instances:
        data = instance.object.data
        if getattr(data, "grids", None) is not None:
            volume_grids.extend(grid.name for grid in data.grids)
    assert "density" in volume_grids, volume_grids

    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.cycles.use_denoising = False
    scene.render.resolution_x = 32
    scene.render.resolution_y = 32
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = str(render_path)
    scene.view_settings.view_transform = "Standard"

    cam_data = blinder.data.cameras.new("Cam")
    cam = blinder.data.objects.new("Cam", cam_data)
    target = Vector((0.0, 0.0, 0.0))
    cam.location = Vector((0.0, -4.0, 0.0))
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(cam)
    scene.camera = cam

    light_data = blinder.data.lights.new("Sun", type="SUN")
    light_data.energy = 4.0
    light = blinder.data.objects.new("Sun", light_data)
    light.rotation_euler = (0.6, 0.2, 0.4)
    scene.collection.objects.link(light)

    material = blinder.data.materials.new("CubeVolume")
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    principled = nodes.new("ShaderNodeVolumePrincipled")
    info = nodes.new("ShaderNodeVolumeInfo")
    principled.inputs["Density"].default_value = 0.0
    links.new(info.outputs["Density"], principled.inputs["Density"])
    links.new(principled.outputs["Volume"], output.inputs["Volume"])
    volume_host.data.materials.append(material)

    meshed.hide_render = True
    blinder.ops.render.render(write_still=True)
    image = blinder.data.images.load(str(render_path))
    pixels = np.array(image.pixels[:], dtype=np.float32).reshape(32, 32, 4)
    blinder.data.images.remove(image)
    luma = pixels[:, :, :3].mean(axis=2)
    center = float(luma[12:20, 12:20].mean())
    corner = float(luma[:4, :4].mean())
    assert center > 0.05, center
    assert center > corner + 0.03, (center, corner)

    for obj in scene.objects:
        obj.select_set(False)
    meshed.hide_render = False
    meshed.select_set(True)
    blinder.context.view_layer.objects.active = meshed
    blinder.ops.wm.usd_export(filepath=str(usd_path), selected_objects_only=True)
    usd_text = usd_path.read_text(encoding="utf-8", errors="replace")
    assert usd_path.stat().st_size > 64, usd_path.stat().st_size
    assert "MeshedVolume" in usd_text or "mesh" in usd_text.lower(), usd_text[:400]

    print(
        "volume_showcase_nodes_test: faces "
        f"{face_count} spans {tuple(round(span, 3) for span in spans)} "
        f"center {center:.4f} corner {corner:.4f} usd {usd_path.stat().st_size}"
    )
    """
)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("BLINDER_BIN", "")
    if not binary:
        print("volume_showcase_nodes_test needs a Blinder binary", file=sys.stderr)
        return 2

    work = Path(os.environ.get("TMPDIR", "/tmp")) / "blinder_volume_showcase_nodes"
    work.mkdir(parents=True, exist_ok=True)
    script = "OUT_DIR = " + repr(str(work)) + "\n" + SCRIPT
    proc = subprocess.run(
        [binary, "--background", "--factory-startup", "--python-expr", script],
        check=False,
        capture_output=True,
        text=True,
    )
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    if proc.returncode != 0 or "volume_showcase_nodes_test:" not in proc.stdout:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
