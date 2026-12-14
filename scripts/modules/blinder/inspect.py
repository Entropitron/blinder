# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Geometric and semantic mesh/scene inspection for headless AI-agent verification."""

from __future__ import annotations

from collections import deque
from typing import Any

import bmesh
import blinder
from mathutils import Vector

from . import api

_DEGENERATE_FACE_AREA = 1e-8
_ZERO_EDGE_LEN_SQ = 1e-14
_DEGENERATE_UV_AREA = 1e-10
_UNIT_EPS = 1e-4


def _count_connected_components(bm: bmesh.types.BMesh) -> int:
    """Count connected vertex components via BFS without modifying `bm`."""
    visited: set[int] = set()
    components = 0
    for vert in bm.verts:
        idx = vert.index
        if idx in visited:
            continue
        components += 1
        queue: deque[bmesh.types.BMVert] = deque([vert])
        visited.add(idx)
        while queue:
            cur = queue.popleft()
            for edge in cur.link_edges:
                other = edge.other_vert(cur)
                oidx = other.index
                if oidx not in visited:
                    visited.add(oidx)
                    queue.append(other)
    return components


def _material_names(mesh: blinder.types.Mesh, obj: blinder.types.Object | None = None) -> list[str | None]:
    """Materials on this mesh, including ones Geometry Nodes assigned via material_index.

    String to Curves and other generators often draw the object slot material
    without copying it onto the evaluated mesh. When the evaluated mesh has no
    material, the object slots still count.
    """
    slots = list(mesh.materials)
    used: set[int] = set()
    for poly in mesh.polygons:
        idx = int(poly.material_index)
        if 0 <= idx < len(slots):
            used.add(idx)
    names: list[str | None] = []
    for idx, mat in enumerate(slots):
        if mat is None and idx not in used:
            continue
        names.append(mat.name if mat is not None else None)
    if any(name for name in names):
        return names
    if obj is None:
        return names
    slot_names = [slot.material.name if slot.material is not None else None for slot in obj.material_slots]
    if any(name for name in slot_names):
        return slot_names
    return names


def _polygon_uv_area(uvs: list[tuple[float, float]]) -> float:
    n = len(uvs)
    if n < 3:
        return 0.0
    area2 = 0.0
    u0, v0 = uvs[0]
    for i in range(1, n - 1):
        u1, v1 = uvs[i]
        u2, v2 = uvs[i + 1]
        area2 += (u1 - u0) * (v2 - v0) - (v1 - v0) * (u2 - u0)
    return abs(area2) * 0.5


def inspect_mesh_geometry(
    target: api.ObjectRef,
    *,
    evaluated: bool = True,
    _depsgraph: blinder.types.Depsgraph | None = None,
    allow_exact_uv_stacks: bool | None = None,
    cross_material: bool = False,
    stacked_materials: list[Any] | None = None,
    tiled_uv_layers: list[Any] | None = None,
) -> dict[str, Any]:
    """Return detailed geometric, topological, UV, and transform diagnostics for a mesh object."""
    import blinder
    obj = api.get_object(target)
    if obj.type != "MESH" or not isinstance(obj.data, blinder.types.Mesh):
        raise TypeError(f"Object {obj.name!r} is type {obj.type!r}, expected 'MESH'")

    if _depsgraph is None:
        api.sync()
    depsgraph = _depsgraph if _depsgraph is not None else blinder.context.evaluated_depsgraph_get()
    obj_eval = obj.evaluated_get(depsgraph) if evaluated else obj

    world_mat = obj_eval.matrix_world.copy()
    det = world_mat.determinant()

    eval_mesh = None
    bm = bmesh.new()
    try:
        if evaluated:
            eval_mesh = obj_eval.to_mesh()
            mesh_src = eval_mesh
        else:
            mesh_src = obj.data

        bm.from_mesh(mesh_src)
        bm.verts.index_update()

        # Transform a copy of vertices into world space for accurate area/volume metrics.
        bmesh.ops.transform(bm, matrix=world_mat, verts=bm.verts)
        bm.normal_update()

        vert_count = len(bm.verts)
        edge_count = len(bm.edges)
        face_count = len(bm.faces)

        tri_count = 0
        quad_count = 0
        ngon_count = 0
        degenerate_faces = 0
        surface_area = 0.0
        smooth_faces = 0

        for face in bm.faces:
            n_verts = len(face.verts)
            tri_count += max(n_verts - 2, 0)
            if n_verts == 4:
                quad_count += 1
            elif n_verts > 4:
                ngon_count += 1
            area = face.calc_area()
            surface_area += area
            if area < _DEGENERATE_FACE_AREA:
                degenerate_faces += 1
            if face.smooth:
                smooth_faces += 1

        loose_verts = sum(1 for v in bm.verts if len(v.link_edges) == 0)
        non_manifold_verts = sum(1 for v in bm.verts if len(v.link_edges) > 0 and not v.is_manifold)

        loose_edges = 0
        wire_edges = 0
        boundary_edges = 0
        non_manifold_edges = 0
        non_contiguous_edges = 0
        zero_length_edges = 0
        for edge in bm.edges:
            n_faces = len(edge.link_faces)
            if n_faces == 0:
                loose_edges += 1
                wire_edges += 1
            elif n_faces == 1:
                boundary_edges += 1
            elif not edge.is_manifold:
                non_manifold_edges += 1
            elif not edge.is_contiguous:
                non_contiguous_edges += 1
            if (edge.verts[0].co - edge.verts[1].co).length_squared < _ZERO_EDGE_LEN_SQ:
                zero_length_edges += 1

        connected_components = _count_connected_components(bm) if vert_count > 0 else 0
        is_manifold = (
            (face_count > 0)
            and (non_manifold_edges == 0)
            and (non_manifold_verts == 0)
            and (non_contiguous_edges == 0)
        )
        is_watertight = (
            (face_count > 0)
            and is_manifold
            and (boundary_edges == 0)
            and (loose_edges == 0)
            and (loose_verts == 0)
        )

        material_names = _material_names(mesh_src, obj)

        signed_volume = float(bm.calc_volume(signed=True)) if face_count > 0 else 0.0
        # Account for negative-determinant world transforms: `bmesh.ops.transform` mirrors
        # vertex positions without flipping loop winding, so divide out the transform sign.
        unmirrored_volume = -signed_volume if det < 0.0 else signed_volume
        inverted_normals_suspected = bool(is_watertight and unmirrored_volume < -1e-9)

        # UV diagnostics on active UV layer.
        uv_layer = bm.loops.layers.uv.active
        uv_layer_names = [uv.name for uv in mesh_src.uv_layers]
        active_uv_name = mesh_src.uv_layers.active.name if mesh_src.uv_layers.active else None
        has_uvs = uv_layer is not None and face_count > 0
        uv_bounds: dict[str, float] | None = None
        active_out_of_unit = False
        uv_out_of_unit = False
        zero_area_uv_faces = 0
        uv_overlap = 0
        uv_stretch = {"median": 0.0, "p95_over_median": 1.0}
        uv_density = {"texture_size": 1.0, "min": 0.0, "max": 0.0, "median": 0.0, "spread": 1.0}
        uv_exact_stacks = 0
        uv_unintentional = 0
        uv_cross = 0
        uv_coverage = 0.0
        uv_by_material: dict[str, Any] = {}
        uv_by_layer: dict[str, Any] = {}

        if has_uvs:
            min_u = float("inf")
            min_v = float("inf")
            max_u = float("-inf")
            max_v = float("-inf")
            for face in bm.faces:
                coords = []
                for loop in face.loops:
                    u, v = loop[uv_layer].uv.x, loop[uv_layer].uv.y
                    coords.append((u, v))
                    if u < min_u:
                        min_u = u
                    if v < min_v:
                        min_v = v
                    if u > max_u:
                        max_u = u
                    if v > max_v:
                        max_v = v
                if _polygon_uv_area(coords) < _DEGENERATE_UV_AREA:
                    zero_area_uv_faces += 1
            if min_u != float("inf"):
                uv_bounds = {
                    "min_u": round(min_u, 6),
                    "min_v": round(min_v, 6),
                    "max_u": round(max_u, 6),
                    "max_v": round(max_v, 6),
                }
                active_out_of_unit = (
                    min_u < -_UNIT_EPS
                    or min_v < -_UNIT_EPS
                    or max_u > 1.0 + _UNIT_EPS
                    or max_v > 1.0 + _UNIT_EPS
                )
            from .uv_islands import classify_uv_layer, mesh_uv_policy, uv_quality

            policy = mesh_uv_policy(obj.data if obj.data is not None else mesh_src)
            if allow_exact_uv_stacks is None:
                mesh_allow = policy["allow_exact_uv_stacks"]
                allow_exact_uv_stacks = True if mesh_allow is None else bool(mesh_allow)
            elif not isinstance(allow_exact_uv_stacks, bool):
                raise TypeError("allow_exact_uv_stacks must be a boolean")
            if not isinstance(cross_material, bool):
                raise TypeError("cross_material must be a boolean")
            merged_stacked = list(stacked_materials or [])
            merged_stacked.extend(policy["stacked_materials"])
            merged_tiled = list(tiled_uv_layers or [])
            merged_tiled.extend(policy["tiled_uv_layers"])
            slot_names = [mat.name if mat is not None else None for mat in mesh_src.materials]
            if not any(slot_names):
                slot_names = [
                    slot.material.name if slot.material is not None else None for slot in obj.material_slots
                ]
            for index, uv in enumerate(mesh_src.uv_layers):
                layer = bm.loops.layers.uv.get(uv.name)
                if layer is None:
                    continue
                quality = uv_quality(
                    bm,
                    layer,
                    texture_size=1.0,
                    cross_material=cross_material,
                    allow_exact_uv_stacks=allow_exact_uv_stacks,
                    stacked_materials=merged_stacked,
                    material_names=slot_names,
                    uv_layer=uv.name,
                )
                kind = classify_uv_layer(
                    uv.name,
                    index,
                    out_of_unit=bool(quality["out_of_unit_square"]),
                    bounds=quality.get("bounds"),
                    tiled_uv_layers=merged_tiled,
                )
                if active_uv_name is not None and uv.name == active_uv_name:
                    kind["out_of_unit_square"] = active_out_of_unit
                    quality["out_of_unit_square"] = active_out_of_unit
                for entry in quality["by_material"].values():
                    entry["tiled"] = bool(kind["tiled"])
                quality["tiled"] = bool(kind["tiled"])
                uv_by_layer[uv.name] = {
                    "name": uv.name,
                    "index": index,
                    "active": uv.name == active_uv_name,
                    "active_render": bool(uv.active_render),
                    **kind,
                    "bounds": quality.get("bounds"),
                    "uv_coverage_pct": quality["uv_coverage_pct"],
                    "overlapping_uv_faces": quality["overlapping_uv_faces"],
                    "exact_stack_faces": quality["exact_stack_faces"],
                    "unintentional_overlap_faces": quality["unintentional_overlap_faces"],
                    "cross_material_overlap_faces": quality["cross_material_overlap_faces"],
                    "zero_area_uv_faces": quality["zero_area_uv_faces"],
                    "stretch": quality["stretch"],
                    "texel_density": quality["texel_density"],
                    "by_material": quality["by_material"],
                }
            active_report = uv_by_layer.get(active_uv_name) if active_uv_name else None
            if active_report is None and uv_by_layer:
                active_report = next(iter(uv_by_layer.values()))
            if active_report is not None:
                uv_overlap = int(active_report["overlapping_uv_faces"])
                uv_stretch = active_report["stretch"]
                uv_density = active_report["texel_density"]
                uv_exact_stacks = int(active_report["exact_stack_faces"])
                uv_unintentional = int(active_report["unintentional_overlap_faces"])
                uv_cross = int(active_report["cross_material_overlap_faces"])
                uv_coverage = active_report["uv_coverage_pct"]
                uv_by_material = active_report["by_material"]
            uv_out_of_unit = any(
                bool(item.get("unit_square_enforced")) and bool(item.get("out_of_unit_square"))
                for item in uv_by_layer.values()
            )
    finally:
        bm.free()
        if eval_mesh is not None:
            obj_eval.to_mesh_clear()

    scale = [float(s) for s in obj.scale]
    rot = [float(r) for r in obj.rotation_euler]
    has_unapplied_scale = any(abs(s - 1.0) > _UNIT_EPS for s in scale)
    has_negative_scale = det < 0.0 or any(s < 0.0 for s in scale)
    has_unapplied_rotation = any(abs(r) > _UNIT_EPS for r in rot)

    materials = material_names
    has_material = any(m is not None for m in materials)
    smooth_ratio = round(smooth_faces / face_count, 4) if face_count > 0 else 0.0

    issues: list[str] = []
    if vert_count == 0 or face_count == 0:
        issues.append("empty_mesh")
    if not is_manifold:
        issues.append("non_manifold")
    if boundary_edges > 0:
        issues.append("open_boundary")
    if inverted_normals_suspected:
        issues.append("inverted_normals_suspected")
    if degenerate_faces > 0:
        issues.append("degenerate_faces")
    if zero_length_edges > 0:
        issues.append("zero_length_edges")
    if loose_verts > 0:
        issues.append("loose_vertices")
    if loose_edges > 0:
        issues.append("loose_edges")
    if face_count > 0 and not has_uvs:
        issues.append("missing_uvs")
    if uv_out_of_unit:
        issues.append("uv_out_of_unit_square")
    if zero_area_uv_faces > 0:
        issues.append("zero_area_uv_faces")
    if not has_material:
        issues.append("missing_material")
    if has_negative_scale:
        issues.append("negative_scale")
    elif has_unapplied_scale:
        issues.append("unapplied_scale")

    world_bounds = api.bounds(obj, world_space=True, evaluated=evaluated, _depsgraph=depsgraph)

    return {
        "name": obj.name,
        "evaluated": bool(evaluated),
        "counts": {
            "vertices": vert_count,
            "edges": edge_count,
            "faces": face_count,
            "triangles": tri_count,
            "quads": quad_count,
            "ngons": ngon_count,
            "loose_vertices": loose_verts,
            "loose_edges": loose_edges,
        },
        "topology": {
            "is_manifold": is_manifold,
            "is_watertight": is_watertight,
            "boundary_edges": boundary_edges,
            "non_manifold_edges": non_manifold_edges,
            "non_manifold_verts": non_manifold_verts,
            "non_contiguous_edges": non_contiguous_edges,
            "wire_edges": wire_edges,
            "degenerate_faces": degenerate_faces,
            "zero_length_edges": zero_length_edges,
            "connected_components": connected_components,
        },
        "metrics": {
            "surface_area": round(surface_area, 6),
            "signed_volume": round(signed_volume, 6),
            "inverted_normals_suspected": inverted_normals_suspected,
            "bounds_world": world_bounds,
        },
        "uvs": {
            "layers": uv_layer_names,
            "active_layer": active_uv_name,
            "has_uvs": has_uvs,
            "bounds": uv_bounds,
            "out_of_unit_square": uv_out_of_unit,
            "zero_area_uv_faces": zero_area_uv_faces,
            "overlapping_uv_faces": uv_overlap,
            "exact_stack_faces": uv_exact_stacks,
            "unintentional_overlap_faces": uv_unintentional,
            "cross_material_overlap_faces": uv_cross,
            "uv_coverage_pct": uv_coverage,
            "stretch": uv_stretch,
            "texel_density": uv_density,
            "by_material": uv_by_material,
            "by_layer": uv_by_layer,
        },
        "shading": {
            "smooth_face_ratio": smooth_ratio,
            "materials": materials,
            "has_material": has_material,
        },
        "transform": {
            "location": [round(float(v), 6) for v in obj.location],
            "rotation_euler": [round(r, 6) for r in rot],
            "scale": [round(s, 6) for s in scale],
            "has_unapplied_scale": has_unapplied_scale,
            "has_negative_scale": has_negative_scale,
            "has_unapplied_rotation": has_unapplied_rotation,
        },
        "issues": issues,
    }


def inspect_scene(*, evaluated: bool = True) -> dict[str, Any]:
    """Return a holistic semantic & geometric diagnostic summary of the current scene."""
    scene = blinder.context.scene
    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()

    objects = api.list_objects()
    counts_by_type: dict[str, int] = {}
    mesh_reports: list[dict[str, Any]] = []
    other_objects: list[dict[str, Any]] = []
    all_issues: list[dict[str, Any]] = []

    total_verts = 0
    total_tris = 0

    scene_min = Vector((float("inf"), float("inf"), float("inf")))
    scene_max = Vector((float("-inf"), float("-inf"), float("-inf")))
    has_bounds = False

    for obj in objects:
        counts_by_type[obj.type] = counts_by_type.get(obj.type, 0) + 1
        if obj.type == "MESH" and obj.data is not None:
            rep = inspect_mesh_geometry(obj, evaluated=evaluated, _depsgraph=depsgraph)
            mesh_reports.append(rep)
            total_verts += rep["counts"]["vertices"]
            total_tris += rep["counts"]["triangles"]
            if rep["counts"]["vertices"] > 0:
                b = rep["metrics"]["bounds_world"]
                bmin = Vector(b["min"])
                bmax = Vector(b["max"])
                scene_min.x = min(scene_min.x, bmin.x)
                scene_min.y = min(scene_min.y, bmin.y)
                scene_min.z = min(scene_min.z, bmin.z)
                scene_max.x = max(scene_max.x, bmax.x)
                scene_max.y = max(scene_max.y, bmax.y)
                scene_max.z = max(scene_max.z, bmax.z)
                has_bounds = True
            for issue in rep["issues"]:
                all_issues.append({"object": obj.name, "issue": issue})
        else:
            other_objects.append(
                {
                    "name": obj.name,
                    "type": obj.type,
                    "location": [round(float(v), 6) for v in obj.location],
                }
            )

    if has_bounds:
        center = (scene_min + scene_max) * 0.5
        dims = scene_max - scene_min
        radius = (scene_max - center).length
        scene_bounds: dict[str, Any] | None = {
            "min": [round(scene_min.x, 6), round(scene_min.y, 6), round(scene_min.z, 6)],
            "max": [round(scene_max.x, 6), round(scene_max.y, 6), round(scene_max.z, 6)],
            "center": [round(center.x, 6), round(center.y, 6), round(center.z, 6)],
            "dimensions": [round(dims.x, 6), round(dims.y, 6), round(dims.z, 6)],
            "bounding_sphere_radius": round(float(radius), 6),
        }
    else:
        scene_bounds = None

    return {
        "scene_name": scene.name if scene is not None else None,
        "render_engine": scene.render.engine if scene is not None else None,
        "active_camera": scene.camera.name if (scene is not None and scene.camera is not None) else None,
        "object_count": len(objects),
        "counts_by_type": counts_by_type,
        "totals": {
            "mesh_objects": len(mesh_reports),
            "vertices": total_verts,
            "triangles": total_tris,
            "materials": len(blinder.data.materials),
            "images": len(blinder.data.images),
        },
        "bounds_world": scene_bounds,
        "meshes": mesh_reports,
        "other_objects": other_objects,
        "issues": all_issues,
    }


__all__ = [
    "inspect_mesh_geometry",
    "inspect_scene",
]
