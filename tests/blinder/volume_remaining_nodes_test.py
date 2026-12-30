#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Remaining volume, SDF, and grid geometry nodes.

Checks that every restored node is allowed and can be added, that an SDF
boolean followed by Grid to Mesh makes a closed mesh of about the right
size, and that Field to Grid plus Sample Grid returns the stored value.

    python3 tests/blinder/volume_remaining_nodes_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap


SCRIPT = textwrap.dedent(
    """
    import blinder
    from blinder.node_allowlist import node_type_allowed

    restored = (
        "GeometryNodeCubeGridTopology",
        "GeometryNodeDistributePointsInGrid",
        "GeometryNodeDistributePointsInVolume",
        "GeometryNodeFieldToGrid",
        "GeometryNodeGetGridNames",
        "GeometryNodeGridAdvect",
        "GeometryNodeGridClip",
        "GeometryNodeGridCurl",
        "GeometryNodeGridDeactivateVoxels",
        "GeometryNodeGridDilateAndErode",
        "GeometryNodeGridDivergence",
        "GeometryNodeGridGradient",
        "GeometryNodeGridInfo",
        "GeometryNodeGridLaplacian",
        "GeometryNodeGridMean",
        "GeometryNodeGridMedian",
        "GeometryNodeGridPrune",
        "GeometryNodeGridSolvePoisson",
        "GeometryNodeGridToPoints",
        "GeometryNodeGridTopologyBoolean",
        "GeometryNodeGridVoxelize",
        "GeometryNodeMeshToDensityGrid",
        "GeometryNodePointsToSDFGrid",
        "GeometryNodePointsToVolume",
        "GeometryNodeSampleGrid",
        "GeometryNodeSampleGridIndex",
        "GeometryNodeSDFGridBoolean",
        "GeometryNodeSDFGridFillet",
        "GeometryNodeSDFGridLaplacian",
        "GeometryNodeSDFGridMean",
        "GeometryNodeSDFGridMeanCurvature",
        "GeometryNodeSDFGridMedian",
        "GeometryNodeSDFGridOffset",
        "GeometryNodeSetGridBackground",
        "GeometryNodeSetGridTransform",
    )
    assert len(restored) == 35, len(restored)
    for name in restored:
        assert node_type_allowed(name), name
        group = blinder.data.node_groups.new("reg_" + name, "GeometryNodeTree")
        node = group.nodes.new(name)
        assert node.bl_idname == name, node.bl_idname
        blinder.data.node_groups.remove(group)
    assert not node_type_allowed("GeometryNodeSimulationInput")
    assert not node_type_allowed("GeometryNodeSimulationOutput")

    def cube_mesh(name, offset=(0.0, 0.0, 0.0)):
        ox, oy, oz = offset
        mesh = blinder.data.meshes.new(name)
        verts = [
            (-1.0 + ox, -1.0 + oy, -1.0 + oz),
            (1.0 + ox, -1.0 + oy, -1.0 + oz),
            (1.0 + ox, 1.0 + oy, -1.0 + oz),
            (-1.0 + ox, 1.0 + oy, -1.0 + oz),
            (-1.0 + ox, -1.0 + oy, 1.0 + oz),
            (1.0 + ox, -1.0 + oy, 1.0 + oz),
            (1.0 + ox, 1.0 + oy, 1.0 + oz),
            (-1.0 + ox, 1.0 + oy, 1.0 + oz),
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

    def mesh_spans(mesh):
        coords = [vertex.co for vertex in mesh.vertices]
        return (
            max(co.x for co in coords) - min(co.x for co in coords),
            max(co.y for co in coords) - min(co.y for co in coords),
            max(co.z for co in coords) - min(co.z for co in coords),
        )

    def assert_closed(mesh):
        edge_faces = {}
        for polygon in mesh.polygons:
            corners = list(polygon.vertices)
            for index, start in enumerate(corners):
                end = corners[(index + 1) % len(corners)]
                key = (start, end) if start < end else (end, start)
                edge_faces[key] = edge_faces.get(key, 0) + 1
        open_edges = [edge for edge, count in edge_faces.items() if count != 2]
        assert not open_edges, f"mesh is open: {len(open_edges)} edges"

    blinder.ops.wm.read_factory_settings(use_empty=True)
    scene = blinder.context.scene

    host = blinder.data.objects.new("BooleanHost", cube_mesh("BooleanHost"))
    cutter = blinder.data.objects.new("BooleanCutter", cube_mesh("BooleanCutter", (1.0, 0.0, 0.0)))
    scene.collection.objects.link(host)
    scene.collection.objects.link(cutter)

    boolean_group, group_in, group_out = geometry_group("SDFBooleanToMesh")
    host_sdf = boolean_group.nodes.new("GeometryNodeMeshToSDFGrid")
    host_sdf.inputs["Voxel Size"].default_value = 0.1
    host_sdf.inputs["Band Width"].default_value = 4
    cutter_info = boolean_group.nodes.new("GeometryNodeObjectInfo")
    cutter_info.inputs["Object"].default_value = cutter
    cutter_info.inputs["As Instance"].default_value = False
    cutter_sdf = boolean_group.nodes.new("GeometryNodeMeshToSDFGrid")
    cutter_sdf.inputs["Voxel Size"].default_value = 0.1
    cutter_sdf.inputs["Band Width"].default_value = 4
    sdf_boolean = boolean_group.nodes.new("GeometryNodeSDFGridBoolean")
    sdf_boolean.operation = "UNION"
    grid_to_mesh = boolean_group.nodes.new("GeometryNodeGridToMesh")
    grid_to_mesh.inputs["Threshold"].default_value = 0.0
    boolean_group.links.new(group_in.outputs["Geometry"], host_sdf.inputs["Mesh"])
    boolean_group.links.new(cutter_info.outputs["Geometry"], cutter_sdf.inputs["Mesh"])
    boolean_group.links.new(host_sdf.outputs["SDF Grid"], sdf_boolean.inputs["Grid"])
    boolean_group.links.new(cutter_sdf.outputs["SDF Grid"], sdf_boolean.inputs["Grid"])
    boolean_group.links.new(sdf_boolean.outputs["Grid"], grid_to_mesh.inputs["Grid"])
    boolean_group.links.new(grid_to_mesh.outputs["Mesh"], group_out.inputs["Geometry"])
    assign(host, boolean_group)

    evaluated = host.evaluated_get(blinder.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        assert len(mesh.polygons) > 0, "SDF boolean to mesh produced no faces"
        assert_closed(mesh)
        spans = mesh_spans(mesh)
        assert 2.6 <= spans[0] <= 3.4, spans
        assert 1.6 <= spans[1] <= 2.4, spans
        assert 1.6 <= spans[2] <= 2.4, spans
        face_count = len(mesh.polygons)
        boolean_spans = spans
    finally:
        evaluated.to_mesh_clear()

    sample_host = blinder.data.objects.new("SampleHost", cube_mesh("SampleHost"))
    scene.collection.objects.link(sample_host)
    sample_group, group_in, group_out = geometry_group("FieldToGridSample")
    sample_sdf = sample_group.nodes.new("GeometryNodeMeshToSDFGrid")
    sample_sdf.inputs["Voxel Size"].default_value = 0.1
    sample_sdf.inputs["Band Width"].default_value = 4
    field_to_grid = sample_group.nodes.new("GeometryNodeFieldToGrid")
    field_to_grid.grid_items.new("FLOAT", "Value")
    field_to_grid.inputs["Value"].default_value = 2.5
    sample_grid = sample_group.nodes.new("GeometryNodeSampleGrid")
    sample_grid.inputs["Position"].default_value = (0.0, 0.0, 0.0)
    store = sample_group.nodes.new("GeometryNodeStoreNamedAttribute")
    store.inputs["Name"].default_value = "sampled"
    sample_group.links.new(group_in.outputs["Geometry"], sample_sdf.inputs["Mesh"])
    sample_group.links.new(sample_sdf.outputs["SDF Grid"], field_to_grid.inputs["Topology"])
    sample_group.links.new(field_to_grid.outputs["Value"], sample_grid.inputs["Grid"])
    sample_group.links.new(group_in.outputs["Geometry"], store.inputs["Geometry"])
    sample_group.links.new(sample_grid.outputs["Value"], store.inputs["Value"])
    sample_group.links.new(store.outputs["Geometry"], group_out.inputs["Geometry"])
    assign(sample_host, sample_group)

    evaluated = sample_host.evaluated_get(blinder.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        attribute = mesh.attributes.get("sampled")
        assert attribute is not None, list(mesh.attributes.keys())
        values = [item.value for item in attribute.data]
        assert values, "sampled attribute is empty"
        assert all(abs(value - 2.5) < 1e-4 for value in values), values[:8]
        sampled = values[0]
    finally:
        evaluated.to_mesh_clear()

    print(
        "volume_remaining_nodes_test: nodes "
        f"{len(restored)} faces {face_count} "
        f"spans {tuple(round(span, 3) for span in boolean_spans)} "
        f"sampled {sampled:.4f}"
    )
    """
)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("BLINDER_BIN", "")
    if not binary:
        print("volume_remaining_nodes_test needs a Blinder binary", file=sys.stderr)
        return 2

    proc = subprocess.run(
        [binary, "--background", "--factory-startup", "--python-expr", SCRIPT],
        check=False,
        capture_output=True,
        text=True,
    )
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    if proc.returncode != 0 or "volume_remaining_nodes_test:" not in proc.stdout:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
