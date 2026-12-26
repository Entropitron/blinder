# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tessellate a stored B-Rep solid into a Blinder mesh in meters."""

from __future__ import annotations

import json
import math
from typing import Any

from .store import MM_TO_M, SolidRecord, _bbox, face_normal, indexed_shapes

_PIVOT_MODES = ("store_origin", "local_datum", "bbox_center")
_DEFAULT_DATUM_PRIORITY = (
    "pitch_axis",
    "axis",
    "seat_plane",
    "shoulder",
    "bottom_plane",
    "top_plane",
)
_TEMPLATE_KINDS = frozenset(
    {
        "box",
        "cylinder",
        "cone",
        "sphere",
        "torus",
        "prism",
        "slotted_screw",
        "jewel_bearing",
        "chaton",
        "hex_bolt",
        "hex_nut",
        "washer",
        "involute",
        "cycloidal",
        "escape_wheel",
        "pallet_fork",
    }
)
# Maps canonical template/shape cache key -> cached datablock metadata.
_MESH_CACHE: dict[str, dict[str, Any]] = {}


def _require_positive(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be a finite number > 0")
    return number


def _transform_point(point: Any, location: Any) -> tuple[float, float, float]:
    if location.IsIdentity():
        return float(point.X()), float(point.Y()), float(point.Z())
    moved = point.Transformed(location.Transformation())
    return float(moved.X()), float(moved.Y()), float(moved.Z())


def _weld_key(point: tuple[float, float, float]) -> tuple[int, int, int]:
    # 1e-6 mm keeps shared B-Rep boundaries welded without merging distinct corners.
    return tuple(int(round(coord * 1_000_000.0)) for coord in point)


def build_mesh_data(
    record: SolidRecord,
    *,
    linear_deflection_mm: float,
    angular_deflection_deg: float,
) -> dict[str, Any]:
    from nanocct.BRep import BRep_Tool
    from nanocct.BRepMesh import BRepMesh_IncrementalMesh
    from nanocct.TopAbs import TopAbs_REVERSED
    from nanocct.TopLoc import TopLoc_Location

    shape = record.shape
    mesher = BRepMesh_IncrementalMesh(
        shape,
        float(linear_deflection_mm),
        False,
        math.radians(float(angular_deflection_deg)),
        True,
    )
    mesher.Perform()
    if not mesher.IsDone():
        raise ValueError(f"tessellation of {record.name!r} failed")

    faces = indexed_shapes(shape, "face")
    vertices_mm: list[tuple[float, float, float]] = []
    weld: dict[tuple[int, int, int], int] = {}
    triangles: list[tuple[int, int, int]] = []
    tri_face: list[int] = []
    corner_normals: list[list[float]] = []

    for face_index, face in enumerate(faces):
        location = TopLoc_Location()
        triangulation = BRep_Tool.Triangulation_s(face, location)
        if triangulation is None:
            continue
        local_to_global: dict[int, int] = {}
        reversed_face = face.Orientation() == TopAbs_REVERSED
        for node_index in range(1, triangulation.NbNodes() + 1):
            point = _transform_point(triangulation.Node(node_index), location)
            key = _weld_key(point)
            welded = weld.get(key)
            if welded is None:
                welded = len(vertices_mm)
                weld[key] = welded
                vertices_mm.append(point)
            local_to_global[node_index] = welded
        for tri_index in range(1, triangulation.NbTriangles() + 1):
            triangle = triangulation.Triangle(tri_index)
            i1, i2, i3 = int(triangle.Value(1)), int(triangle.Value(2)), int(triangle.Value(3))
            if reversed_face:
                i2, i3 = i3, i2
            triangles.append((local_to_global[i1], local_to_global[i2], local_to_global[i3]))
            tri_face.append(face_index)
            for node_index in (i1, i2, i3):
                if triangulation.HasUVNodes():
                    uv = triangulation.UVNode(node_index)
                    normal = face_normal(face, float(uv.X()), float(uv.Y()))
                else:
                    normal = face_normal(face, 0.0, 0.0)
                corner_normals.append(normal)

    if not triangles:
        raise ValueError(f"tessellation of {record.name!r} produced no triangles")

    tags = []
    for face_index in range(len(faces)):
        tag = record.face_tags.get(face_index) or record.name
        if tag not in tags:
            tags.append(tag)
    material_of_face = [
        tags.index(record.face_tags.get(face_index) or record.name)
        for face_index in range(len(faces))
    ]
    vertices_m = [
        (point[0] * MM_TO_M, point[1] * MM_TO_M, point[2] * MM_TO_M)
        for point in vertices_mm
    ]
    return {
        "vertices_m": vertices_m,
        "triangles": triangles,
        "tri_face": tri_face,
        "corner_normals": corner_normals,
        "material_of_face": material_of_face,
        "material_tags": tags,
        "face_count": len(faces),
    }


def _edge_key(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def _watertight(triangles: list[tuple[int, int, int]]) -> bool:
    uses: dict[tuple[int, int], int] = {}
    for tri in triangles:
        for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
            key = _edge_key(a, b)
            uses[key] = uses.get(key, 0) + 1
    return bool(uses) and all(count == 2 for count in uses.values())


def _mark_sharp(mesh: Any, tri_face: list[int], corner_normals: list[list[float]], crease_deg: float) -> int:
    edge_faces: dict[tuple[int, int], list[int]] = {}
    edge_normals: dict[tuple[int, int], list[list[float]]] = {}
    for poly in mesh.polygons:
        face_id = tri_face[poly.index]
        loops = list(poly.loop_indices)
        verts = list(poly.vertices)
        for corner, vert in enumerate(verts):
            nxt = verts[(corner + 1) % len(verts)]
            key = _edge_key(int(vert), int(nxt))
            edge_faces.setdefault(key, []).append(face_id)
            edge_normals.setdefault(key, []).append(corner_normals[loops[corner]])
    sharp = 0
    for edge in mesh.edges:
        key = _edge_key(int(edge.vertices[0]), int(edge.vertices[1]))
        faces = edge_faces.get(key, [])
        if len(set(faces)) < 2:
            edge.use_edge_sharp = False
            continue
        normals = edge_normals.get(key, [])
        angle = 0.0
        if len(normals) >= 2:
            dot = sum(a * b for a, b in zip(normals[0], normals[1]))
            dot = max(-1.0, min(1.0, dot))
            angle = math.degrees(math.acos(dot))
        edge.use_edge_sharp = angle > crease_deg
        if edge.use_edge_sharp:
            sharp += 1
    return sharp


def _resolve_pivot(
    record: SolidRecord,
    pivot: str,
    pivot_datum: str | None,
) -> tuple[tuple[float, float, float], str | None]:
    if not isinstance(pivot, str) or pivot not in _PIVOT_MODES:
        raise ValueError("pivot must be 'store_origin', 'local_datum', or 'bbox_center'")
    if pivot_datum is not None and (not isinstance(pivot_datum, str) or not pivot_datum):
        raise ValueError("pivot_datum must be a non-empty string")
    if pivot == "store_origin":
        if pivot_datum is not None:
            raise ValueError("pivot_datum requires pivot='local_datum'")
        return (0.0, 0.0, 0.0), None
    if pivot == "bbox_center":
        if pivot_datum is not None:
            raise ValueError("pivot_datum requires pivot='local_datum'")
        box = _bbox(record.shape)
        center_mm = (
            0.5 * (box[0] + box[3]),
            0.5 * (box[1] + box[4]),
            0.5 * (box[2] + box[5]),
        )
        return (center_mm[0] * MM_TO_M, center_mm[1] * MM_TO_M, center_mm[2] * MM_TO_M), None
    # pivot == "local_datum"
    if not record.datums:
        raise ValueError(f"solid {record.name!r} has no datums for pivot='local_datum'")
    if pivot_datum is not None:
        datum = record.datums.get(pivot_datum)
        if datum is None:
            known = ", ".join(sorted(record.datums))
            raise ValueError(f"datum {pivot_datum!r} not found on {record.name!r} (available: {known})")
        chosen_name = pivot_datum
    else:
        chosen_name = None
        for candidate in _DEFAULT_DATUM_PRIORITY:
            if candidate in record.datums:
                chosen_name = candidate
                break
        if chosen_name is None:
            chosen_name = next(iter(record.datums))
        datum = record.datums[chosen_name]
    origin_mm = datum.get("origin_mm")
    if not isinstance(origin_mm, (list, tuple)) or len(origin_mm) != 3:
        raise ValueError(f"datum {chosen_name!r} on {record.name!r} has no valid origin_mm")
    pivot_m = (
        float(origin_mm[0]) * MM_TO_M,
        float(origin_mm[1]) * MM_TO_M,
        float(origin_mm[2]) * MM_TO_M,
    )
    return pivot_m, chosen_name


def _mesh_cache_key(
    record: SolidRecord,
    *,
    linear: float,
    angular: float,
    crease: float,
    pivot: str,
    resolved_datum: str | None,
) -> str:
    tags = sorted((int(k), str(v)) for k, v in record.face_tags.items())
    recipe = record.recipe if isinstance(record.recipe, dict) else {}
    rotation = recipe.get("rotation_deg") or [0.0, 0.0, 0.0]
    zero_rot = (
        isinstance(rotation, (list, tuple))
        and len(rotation) == 3
        and all(abs(float(v)) <= 1e-12 for v in rotation)
    )
    # Parameterized template solids positioned only by translation share identical
    # local vertices when tessellated around a local datum or bbox center.
    if record.kind in _TEMPLATE_KINDS and pivot in ("local_datum", "bbox_center") and zero_rot:
        template_recipe = {k: v for k, v in recipe.items() if k != "origin_mm"}
        payload = {
            "scope": "template",
            "kind": record.kind,
            "recipe": template_recipe,
            "tags": tags,
            "linear": linear,
            "angular": angular,
            "crease": crease,
            "pivot": pivot,
            "datum": resolved_datum,
        }
    else:
        payload = {
            "scope": "shape",
            "shape_id": id(record.shape),
            "name": record.name,
            "tags": tags,
            "linear": linear,
            "angular": angular,
            "crease": crease,
            "pivot": pivot,
            "datum": resolved_datum,
        }
    return json.dumps(payload, sort_keys=True, default=str)


def tessellate_record(
    record: SolidRecord,
    *,
    mesh_name: str,
    linear_deflection_mm: float = 0.1,
    angular_deflection_deg: float = 20.0,
    crease_angle_deg: float = 30.0,
    pivot: str = "store_origin",
    pivot_datum: str | None = None,
    share_mesh: bool = False,
    instance: bool = False,
) -> dict[str, Any]:
    import blinder
    from mathutils import Vector

    linear = _require_positive(linear_deflection_mm, "linear_deflection_mm")
    angular = _require_positive(angular_deflection_deg, "angular_deflection_deg")
    crease = float(crease_angle_deg)
    if not math.isfinite(crease) or crease < 0.0 or crease > 180.0:
        raise ValueError("crease_angle_deg must be between 0 and 180")
    if not isinstance(mesh_name, str) or not mesh_name:
        raise ValueError("mesh name must be a non-empty string")
    if not isinstance(share_mesh, bool) or not isinstance(instance, bool):
        raise ValueError("share_mesh and instance must be booleans")

    pivot_m, resolved_datum = _resolve_pivot(record, pivot, pivot_datum)
    use_cache = bool(share_mesh or instance)
    cache_key = _mesh_cache_key(
        record,
        linear=linear,
        angular=angular,
        crease=crease,
        pivot=pivot,
        resolved_datum=resolved_datum,
    )

    existing = blinder.data.objects.get(mesh_name)
    if existing is not None:
        blinder.data.objects.remove(existing, do_unlink=True)

    cached_entry = _MESH_CACHE.get(cache_key) if use_cache else None
    cached_mesh = None
    if cached_entry is not None:
        cand = blinder.data.meshes.get(cached_entry["mesh_datablock"])
        if cand is not None and cand.get("_blinder_solid_cache_key") == cache_key:
            cached_mesh = cand
        else:
            _MESH_CACHE.pop(cache_key, None)

    px, py, pz = pivot_m
    if cached_mesh is not None:
        mesh = cached_mesh
        obj = blinder.data.objects.new(mesh_name, mesh)
        obj.location = (px, py, pz)
        obj["_blinder_pivot_m"] = [px, py, pz]
        blinder.context.scene.collection.objects.link(obj)
        local_bbox = list(cached_entry["local_bbox_m"])
        world_bbox = [
            local_bbox[0] + px,
            local_bbox[1] + py,
            local_bbox[2] + pz,
            local_bbox[3] + px,
            local_bbox[4] + py,
            local_bbox[5] + pz,
        ]
        return {
            "name": record.name,
            "mesh": obj.name,
            "mesh_datablock": mesh.name,
            "shared_mesh": True,
            "units": "m",
            "vertices": len(mesh.vertices),
            "triangles": len(mesh.polygons),
            "face_groups": [dict(g) for g in cached_entry["face_groups"]],
            "material_slots": list(cached_entry["material_slots"]),
            "sharp_edges": int(cached_entry["sharp_edges"]),
            "bbox_m": world_bbox,
            "local_bbox_m": local_bbox,
            "pivot": pivot,
            "pivot_datum": resolved_datum,
            "pivot_m": [px, py, pz],
            "watertight": bool(cached_entry["watertight"]),
            "linear_deflection_mm": linear,
            "angular_deflection_deg": angular,
            "crease_angle_deg": crease,
        }

    data = build_mesh_data(
        record,
        linear_deflection_mm=linear,
        angular_deflection_deg=angular,
    )
    if px != 0.0 or py != 0.0 or pz != 0.0:
        local_verts = [(vx - px, vy - py, vz - pz) for vx, vy, vz in data["vertices_m"]]
    else:
        local_verts = data["vertices_m"]

    mesh = blinder.data.meshes.new(f"{mesh_name}_Mesh")
    mesh.from_pydata(local_verts, [], data["triangles"])
    mesh.validate(verbose=False)
    mesh.update()

    for tag in data["material_tags"]:
        material = blinder.data.materials.get(tag) or blinder.data.materials.new(tag)
        mesh.materials.append(material)
    for poly in mesh.polygons:
        face_id = data["tri_face"][poly.index]
        poly.material_index = data["material_of_face"][face_id]
        poly.use_smooth = True

    attribute = mesh.attributes.get("solid_face_id") or mesh.attributes.new(
        "solid_face_id", "INT", "FACE"
    )
    for poly in mesh.polygons:
        attribute.data[poly.index].value = int(data["tri_face"][poly.index])

    sharp = _mark_sharp(mesh, data["tri_face"], data["corner_normals"], crease)
    mesh.normals_split_custom_set([Vector(normal) for normal in data["corner_normals"]])
    mesh.update()

    obj = blinder.data.objects.new(mesh_name, mesh)
    obj.location = (px, py, pz)
    obj["_blinder_pivot_m"] = [px, py, pz]
    blinder.context.scene.collection.objects.link(obj)

    xs = [vertex[0] for vertex in local_verts]
    ys = [vertex[1] for vertex in local_verts]
    zs = [vertex[2] for vertex in local_verts]
    local_bbox = [min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)]
    world_bbox = [
        local_bbox[0] + px,
        local_bbox[1] + py,
        local_bbox[2] + pz,
        local_bbox[3] + px,
        local_bbox[4] + py,
        local_bbox[5] + pz,
    ]
    groups = []
    for face_index in range(data["face_count"]):
        groups.append({
            "face_id": face_index,
            "tag": record.face_tags.get(face_index) or record.name,
            "material_index": data["material_of_face"][face_index],
            "triangles": sum(1 for face_id in data["tri_face"] if face_id == face_index),
        })
    watertight = _watertight(data["triangles"])
    if use_cache:
        mesh["_blinder_solid_cache_key"] = cache_key
        _MESH_CACHE[cache_key] = {
            "mesh_datablock": mesh.name,
            "face_groups": [dict(g) for g in groups],
            "material_slots": list(data["material_tags"]),
            "sharp_edges": sharp,
            "local_bbox_m": list(local_bbox),
            "watertight": watertight,
        }
    return {
        "name": record.name,
        "mesh": obj.name,
        "mesh_datablock": mesh.name,
        "shared_mesh": False,
        "units": "m",
        "vertices": len(mesh.vertices),
        "triangles": len(mesh.polygons),
        "face_groups": groups,
        "material_slots": list(data["material_tags"]),
        "sharp_edges": sharp,
        "bbox_m": world_bbox,
        "local_bbox_m": local_bbox,
        "pivot": pivot,
        "pivot_datum": resolved_datum,
        "pivot_m": [px, py, pz],
        "watertight": watertight,
        "linear_deflection_mm": linear,
        "angular_deflection_deg": angular,
        "crease_angle_deg": crease,
    }
