# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Copy a sculpt mesh's normals onto a retopo mesh, and attach a baked normal map.

Custom normals are sampled in world space from the source surface and stored on
the result's loops. A baked normal map is recorded on the object and linked into
its material so a beauty render shades with it. Clay renders read the same path.
"""

from __future__ import annotations

NORMAL_MAP_KEY = "blinder_normal_map"


class NormalTransferError(Exception):
    """The normals could not be copied onto the retopo mesh."""


def transfer_custom_normals(result, source) -> dict:
    """Write source loop normals onto ``result``.

    Custom split normals are interpolated across the hit triangle. A source
    without that layer contributes its vertex normals instead. Result vertex
    positions are not moved.
    """
    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    if result.type != "MESH" or source.type != "MESH":
        raise NormalTransferError("normal transfer needs two meshes")
    source_mesh = source.data
    result_mesh = result.data
    source_mesh.update()
    if len(source_mesh.polygons) == 0 or len(result_mesh.loops) == 0:
        raise NormalTransferError("normal transfer needs faces on both meshes")
    loop_normals, kind = _source_loop_normals(source_mesh)
    source_mesh.calc_loop_triangles()
    if len(source_mesh.loop_triangles) == 0:
        raise NormalTransferError("normal transfer needs faces on both meshes")
    world, matrix = _world_positions(source_mesh, source.matrix_world)
    triangles = [
        (int(tri.vertices[0]), int(tri.vertices[1]), int(tri.vertices[2]))
        for tri in source_mesh.loop_triangles
    ]
    loop_index = [
        (int(tri.loops[0]), int(tri.loops[1]), int(tri.loops[2]))
        for tri in source_mesh.loop_triangles
    ]
    tree = BVHTree.FromPolygons(
        [tuple(float(value) for value in row) for row in world],
        triangles,
        all_triangles=True,
    )
    to_world = _normal_to_world(matrix)
    result_normals = _sample_result(
        result_mesh,
        result.matrix_world,
        tree,
        world,
        triangles,
        loop_index,
        loop_normals,
        to_world,
    )
    result_mesh.normals_split_custom_set([Vector(row) for row in result_normals["normals"]])
    result_mesh.update()
    return {
        "applied": True,
        "source": kind,
        "corners": int(len(result_normals["normals"])),
        "misses": int(result_normals["misses"]),
        "miss_corners": list(result_normals["miss_corners"]),
        "fallback": result_normals["fallback"],
    }


def assign_baked_normal(obj, filepath: str) -> None:
    """Remember ``filepath`` and link it into the object's surface shader.

    Beauty renders use the object's material, so the map has to live there.
    """
    import blinder

    if not isinstance(filepath, str) or not filepath:
        raise NormalTransferError("baked normal map path is empty")
    image = blinder.data.images.load(filepath, check_existing=True)
    _non_color(image)
    obj[NORMAL_MAP_KEY] = filepath
    mesh = obj.data
    if len(mesh.materials) == 0:
        mesh.materials.append(_neutral_material(f"{obj.name}_normal"))
    for material in mesh.materials:
        if material is None:
            continue
        material.use_nodes = True
        tree = material.node_tree
        if tree is None:
            continue
        for node in tree.nodes:
            if node.type == "BSDF_PRINCIPLED" and "Normal" in node.inputs:
                if not node.inputs["Normal"].is_linked:
                    link_normal_map(tree, node, image)


def baked_normal_image(targets):
    """The one baked normal map shared by the render targets, or None."""
    import os

    import blinder

    from .. import api

    if targets is None:
        objects = [obj for obj in api.list_objects() if getattr(obj, "type", None) == "MESH"]
    else:
        objects = [obj for obj in api._resolve_objects(targets) if getattr(obj, "type", None) == "MESH"]
    paths = []
    for obj in objects:
        path = obj.get(NORMAL_MAP_KEY)
        if isinstance(path, str) and path and os.path.isfile(path) and path not in paths:
            paths.append(path)
    if len(paths) != 1:
        return None
    image = blinder.data.images.load(paths[0], check_existing=True)
    _non_color(image)
    return image


def link_normal_map(tree, bsdf, image) -> None:
    """Connect ``image`` to ``bsdf``'s Normal input through a tangent-space map."""
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.interpolation = "Smart"
    coord = tree.nodes.new("ShaderNodeTexCoord")
    normal_map = tree.nodes.new("ShaderNodeNormalMap")
    normal_map.space = "TANGENT"
    tree.links.new(coord.outputs["UV"], tex.inputs["Vector"])
    tree.links.new(tex.outputs["Color"], normal_map.inputs["Color"])
    tree.links.new(normal_map.outputs["Normal"], bsdf.inputs["Normal"])


def _non_color(image) -> None:
    try:
        image.colorspace_settings.name = "Non-Color"
    except (AttributeError, TypeError, RuntimeError):
        return


def _neutral_material(name: str):
    import blinder

    material = blinder.data.materials.new(name=name)
    material.use_nodes = True
    tree = material.node_tree
    bsdf = next((node for node in tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        tree.nodes.clear()
        output = tree.nodes.new("ShaderNodeOutputMaterial")
        bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
        tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    if "Base Color" in bsdf.inputs:
        bsdf.inputs["Base Color"].default_value = (0.8, 0.8, 0.78, 1.0)
    if "Roughness" in bsdf.inputs:
        bsdf.inputs["Roughness"].default_value = 0.55
    return material


def _has_custom_normals(mesh) -> bool:
    if getattr(mesh, "has_custom_normals", False):
        return True
    attributes = getattr(mesh, "attributes", None)
    if attributes is None:
        return False
    try:
        return attributes.get("custom_normal") is not None
    except (AttributeError, TypeError, RuntimeError):
        return False


def _source_loop_normals(mesh):
    import numpy as np

    count = len(mesh.loops)
    if _has_custom_normals(mesh) and hasattr(mesh, "corner_normals") and len(mesh.corner_normals) == count:
        rows = np.empty((count, 3), dtype=np.float32)
        mesh.corner_normals.foreach_get("vector", rows.ravel())
        return rows.astype(np.float64), "custom"
    vertex_count = len(mesh.vertices)
    vertices = np.empty((vertex_count, 3), dtype=np.float64)
    if vertex_count:
        mesh.vertices.foreach_get("normal", vertices.ravel())
    loops = np.empty(count, dtype=np.int32)
    if count:
        mesh.loops.foreach_get("vertex_index", loops)
    return vertices[loops], "vertex"


def _world_positions(mesh, matrix_world):
    import numpy as np

    count = len(mesh.vertices)
    coords = np.empty((count, 3), dtype=np.float64)
    if count:
        mesh.vertices.foreach_get("co", coords.ravel())
    matrix = np.array(matrix_world, dtype=np.float64)
    hom = np.ones((count, 4), dtype=np.float64)
    hom[:, :3] = coords
    return (hom @ matrix.T)[:, :3], matrix


def _normal_to_world(matrix):
    import numpy as np

    linear = np.array(matrix, dtype=np.float64)[:3, :3]
    try:
        return np.linalg.inv(linear).T
    except np.linalg.LinAlgError:
        return np.eye(3)


def _sample_result(mesh, matrix_world, tree, source_world, triangles, loop_index, loop_normals, to_world):
    import numpy as np
    from mathutils import Vector

    count = len(mesh.loops)
    corners = np.empty(count, dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", corners)
    vertex_count = len(mesh.vertices)
    coords = np.empty((vertex_count, 3), dtype=np.float64)
    if vertex_count:
        mesh.vertices.foreach_get("co", coords.ravel())
    matrix = np.array(matrix_world, dtype=np.float64)
    hom = np.ones((vertex_count, 4), dtype=np.float64)
    hom[:, :3] = coords
    world = (hom @ matrix.T)[:, :3]
    linear = matrix[:3, :3]
    dest_normals = np.empty((vertex_count, 3), dtype=np.float64)
    if vertex_count:
        mesh.vertices.foreach_get("normal", dest_normals.ravel())
    sampled = np.zeros((count, 3), dtype=np.float64)
    misses = 0
    miss_corners = []
    used_dest = 0
    used_z = 0
    for index, vertex_index in enumerate(corners):
        point = world[int(vertex_index)]
        found = tree.find_nearest(Vector((float(point[0]), float(point[1]), float(point[2]))))
        normal = _hit_normal(found, point, source_world, triangles, loop_index, loop_normals, to_world)
        if normal is None:
            misses += 1
            miss_corners.append(int(index))
            dest = dest_normals[int(vertex_index)]
            dest_len = float(np.linalg.norm(dest))
            if dest_len > 1e-12:
                sampled[index] = dest / dest_len
                used_dest += 1
                continue
            normal = np.array((0.0, 0.0, 1.0), dtype=np.float64)
            used_z += 1
            local = normal
            sampled[index] = local
            continue
        local = linear.T @ normal
        length = float(np.linalg.norm(local))
        if length > 1e-12:
            sampled[index] = local / length
        else:
            dest = dest_normals[int(vertex_index)]
            dest_len = float(np.linalg.norm(dest))
            if dest_len > 1e-12:
                sampled[index] = dest / dest_len
                misses += 1
                miss_corners.append(int(index))
                used_dest += 1
            else:
                sampled[index] = np.array((0.0, 0.0, 1.0))
                misses += 1
                miss_corners.append(int(index))
                used_z += 1
    fallback = "destination_normal" if used_dest and not used_z else ("plus_z" if used_z else None)
    if used_dest and used_z:
        fallback = "destination_normal_then_plus_z"
    return {
        "normals": sampled,
        "misses": misses,
        "miss_corners": miss_corners[:256],
        "fallback": fallback,
    }


def _hit_normal(found, point, source_world, triangles, loop_index, loop_normals, to_world):
    import numpy as np

    if found is None or found[0] is None or found[2] is None:
        return None
    triangle = int(found[2])
    if triangle < 0 or triangle >= len(triangles):
        return None
    verts = triangles[triangle]
    loops = loop_index[triangle]
    location = np.array((float(found[0].x), float(found[0].y), float(found[0].z)), dtype=np.float64)
    weights = _barycentric(
        location,
        source_world[verts[0]],
        source_world[verts[1]],
        source_world[verts[2]],
    )
    normal = (
        weights[0] * loop_normals[loops[0]]
        + weights[1] * loop_normals[loops[1]]
        + weights[2] * loop_normals[loops[2]]
    )
    world_normal = to_world @ normal
    length = float(np.linalg.norm(world_normal))
    if length <= 1e-12:
        return None
    return world_normal / length


def _barycentric(point, a, b, c):
    import numpy as np

    v0 = b - a
    v1 = c - a
    v2 = point - a
    d00 = float(np.dot(v0, v0))
    d01 = float(np.dot(v0, v1))
    d11 = float(np.dot(v1, v1))
    d20 = float(np.dot(v2, v0))
    d21 = float(np.dot(v2, v1))
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-20:
        return (1.0, 0.0, 0.0)
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u = 1.0 - v - w
    return (u, v, w)
