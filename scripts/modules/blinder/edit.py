# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mesh edit operations and bounds normalization for headless scenes.

Selection is a dict combined with AND. Operations use the bmesh operators in
``source/blender/bmesh/operators`` and write the result back onto the mesh.
"""

from __future__ import annotations

import math
from typing import Any

import blinder
import bmesh
from mathutils import Matrix, Vector

from . import api

EDIT_ACTIONS = (
    "extrude",
    "inset",
    "bevel",
    "bridge",
    "dissolve",
    "delete",
    "split",
    "mirror",
    "symmetrize",
    "bisect",
    "normalize",
)
_SPLIT_MODES = ("island", "material", "normal")
_SYMMETRY_DIRECTIONS = ("-X", "-Y", "-Z", "X", "Y", "Z")
_MIRROR_AXES = ("X", "Y", "Z")


def _require_number(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return number


def _vec3(value: Any, name: str) -> Vector:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{name} must be a 3-vector, got {value!r}")
    vector = Vector((_require_number(name, item) for item in value))
    return vector


def _single_user_mesh(obj: blinder.types.Object) -> blinder.types.Mesh:
    mesh = api._require_mesh(obj)
    if mesh.users > 1:
        mesh = mesh.copy()
        obj.data = mesh
    return mesh


def _face_islands(faces: list[bmesh.types.BMFace]) -> list[list[bmesh.types.BMFace]]:
    remaining = set(faces)
    islands: list[list[bmesh.types.BMFace]] = []
    while remaining:
        start = remaining.pop()
        stack = [start]
        island = [start]
        while stack:
            face = stack.pop()
            for edge in face.edges:
                for other in edge.link_faces:
                    if other in remaining:
                        remaining.remove(other)
                        stack.append(other)
                        island.append(other)
        islands.append(island)
    islands.sort(key=lambda group: -sum(face.calc_area() for face in group))
    return islands


def _select_faces(obj: blinder.types.Object, bm: bmesh.types.BMesh, select: dict[str, Any] | None) -> list[bmesh.types.BMFace]:
    faces = list(bm.faces)
    if not select:
        return faces
    if not isinstance(select, dict):
        raise TypeError("select must be an object")
    if "normal" in select or "normal_angle_deg" in select:
        direction = _vec3(select.get("normal", (0.0, 0.0, 1.0)), "select.normal")
        if direction.length <= 1e-8:
            raise ValueError("select.normal must be a non-zero direction")
        direction.normalize()
        angle = _require_number("select.normal_angle_deg", select.get("normal_angle_deg", 30.0))
        if not 0.0 <= angle <= 180.0:
            raise ValueError(f"select.normal_angle_deg must be between 0 and 180, got {angle}")
        limit = math.cos(math.radians(angle))
        faces = [face for face in faces if face.normal.dot(direction) >= limit - 1e-6]
    if "bbox_min" in select or "bbox_max" in select:
        low = _vec3(select.get("bbox_min", (-1e9, -1e9, -1e9)), "select.bbox_min")
        high = _vec3(select.get("bbox_max", (1e9, 1e9, 1e9)), "select.bbox_max")
        faces = [
            face
            for face in faces
            if all(low[axis] - 1e-6 <= face.calc_center_median()[axis] <= high[axis] + 1e-6 for axis in range(3))
        ]
    if "material" in select:
        material = select["material"]
        if isinstance(material, str):
            slots = [slot.material.name if slot.material is not None else "" for slot in obj.material_slots]
            if material not in slots:
                raise ValueError(f"select.material {material!r} is not a slot on {obj.name!r}")
            index = slots.index(material)
        elif isinstance(material, int) and not isinstance(material, bool):
            index = material
        else:
            raise TypeError("select.material must be a material name or slot index")
        faces = [face for face in faces if face.material_index == index]
    if "min_area" in select:
        minimum = _require_number("select.min_area", select["min_area"])
        faces = [face for face in faces if face.calc_area() >= minimum]
    if "group" in select:
        group_name = select["group"]
        if not isinstance(group_name, str) or not group_name:
            raise ValueError("select.group must be a vertex group name")
        group = obj.vertex_groups.get(group_name)
        if group is None:
            raise ValueError(f"select.group {group_name!r} is not a vertex group on {obj.name!r}")
        layer = bm.verts.layers.deform.active
        if layer is None:
            faces = []
        else:
            index = group.index
            faces = [
                face
                for face in faces
                if face.verts and all(vert[layer].get(index, 0.0) > 0.0 for vert in face.verts)
            ]
    if "island" in select:
        islands = _face_islands(faces)
        choice = select["island"]
        if choice == "largest":
            index = 0
        elif isinstance(choice, int) and not isinstance(choice, bool):
            index = choice
        else:
            raise ValueError("select.island must be an index or 'largest'")
        if not islands or not 0 <= index < len(islands):
            raise ValueError(f"select.island {choice!r} is outside 0..{max(len(islands) - 1, 0)}")
        faces = islands[index]
    return faces


def _geom(elements: list[Any]) -> list[Any]:
    verts = {vert for face in elements for vert in getattr(face, "verts", ())}
    edges = {edge for face in elements for edge in getattr(face, "edges", ())}
    return list(verts | edges | set(elements))


def _counts(mesh: blinder.types.Mesh) -> dict[str, int]:
    return {"vertices": len(mesh.vertices), "edges": len(mesh.edges), "faces": len(mesh.polygons)}


def _write(bm: bmesh.types.BMesh, mesh: blinder.types.Mesh) -> None:
    bm.normal_update()
    bm.to_mesh(mesh)
    mesh.update()
    api.sync()


def _extrude(bm: bmesh.types.BMesh, faces: list[bmesh.types.BMFace], distance: float) -> None:
    direction = Vector((0.0, 0.0, 0.0))
    for face in faces:
        direction += face.normal
    if direction.length <= 1e-8:
        direction = Vector((0.0, 0.0, 1.0))
    direction.normalize()
    result = bmesh.ops.extrude_face_region(bm, geom=list(faces))
    extruded = [item for item in result["geom"] if type(item).__name__ == "BMVert"]
    offset = direction * float(distance)
    for vert in extruded:
        vert.co += offset


def _boundary_edges(faces: list[bmesh.types.BMFace]) -> list[bmesh.types.BMEdge]:
    chosen = set(faces)
    edges: list[bmesh.types.BMEdge] = []
    seen: set[bmesh.types.BMEdge] = set()
    for face in faces:
        for edge in face.edges:
            if edge in seen:
                continue
            seen.add(edge)
            linked = [link for link in edge.link_faces if link in chosen]
            if len(linked) == 1:
                edges.append(edge)
    return edges


def _split_groups(
    faces: list[bmesh.types.BMFace],
    mode: str,
    angle_deg: float,
) -> list[list[bmesh.types.BMFace]]:
    if mode == "island":
        return _face_islands(faces)
    if mode == "material":
        buckets: dict[int, list[bmesh.types.BMFace]] = {}
        for face in faces:
            buckets.setdefault(int(face.material_index), []).append(face)
        return list(buckets.values())
    if mode != "normal":
        raise ValueError(f"split mode must be one of {list(_SPLIT_MODES)}, got {mode!r}")
    buckets = {}
    for face in faces:
        normal = face.normal
        axis = max(range(3), key=lambda index: abs(float(normal[index])))
        sign = 1 if float(normal[axis]) >= 0.0 else -1
        buckets.setdefault((axis, sign), []).append(face)
    if angle_deg < 180.0:
        return list(buckets.values())
    return [faces]


def _split_objects(
    obj: blinder.types.Object,
    bm: bmesh.types.BMesh,
    groups: list[list[bmesh.types.BMFace]],
) -> list[str]:
    if len(groups) <= 1:
        return []
    created: list[str] = []
    collection = obj.users_collection[0] if obj.users_collection else blinder.context.scene.collection
    # Keep the first group on the source. Each later group becomes its own object.
    for index, group in enumerate(groups[1:], start=1):
        duplicate = obj.copy()
        duplicate.data = obj.data.copy()
        duplicate.name = f"{obj.name}_split_{index}"
        collection.objects.link(duplicate)
        created.append(duplicate.name)
        drop = bmesh.new()
        try:
            drop.from_mesh(duplicate.data)
            drop.faces.ensure_lookup_table()
            keep = {face.index for face in group}
            remove = [face for face in drop.faces if face.index not in keep]
            if remove:
                bmesh.ops.delete(drop, geom=remove, context="FACES")
            _write(drop, duplicate.data)
        finally:
            drop.free()
    remove_source = [face for face in bm.faces if face not in set(groups[0])]
    if remove_source:
        bmesh.ops.delete(bm, geom=remove_source, context="FACES")
    return created


def _normalize_object(obj: blinder.types.Object, params: dict[str, Any]) -> dict[str, Any]:
    dimensions = params.get("dimensions")
    max_size = params.get("max_size")
    origin = str(params.get("origin", "bounds_center"))
    apply = params.get("apply", True)
    if origin not in ("bottom_center", "bounds_center"):
        raise ValueError("origin must be 'bottom_center' or 'bounds_center'")
    if not isinstance(apply, bool):
        raise TypeError("apply must be a boolean")
    api.apply_transform(obj, location=False, rotation=True, scale=True)
    box = api.bounds(obj, world_space=True, evaluated=False)
    current = box["dimensions"]
    scale = [1.0, 1.0, 1.0]
    if dimensions is not None:
        target = _vec3(dimensions, "dimensions")
        for axis in range(3):
            if current[axis] > 1e-8 and float(target[axis]) >= 0.0:
                scale[axis] = float(target[axis]) / current[axis]
    elif max_size is not None:
        limit = _require_number("max_size", max_size)
        if limit <= 0.0:
            raise ValueError("max_size must be positive")
        largest = max(current)
        if largest > 1e-8:
            factor = limit / largest
            scale = [factor, factor, factor]
    obj.scale = Vector(scale)
    api.apply_transform(obj, location=False, rotation=False, scale=True)
    box = api.bounds(obj, world_space=True, evaluated=False)
    center = box["center"]
    if origin == "bottom_center":
        point = (center[0], center[1], box["min"][2])
    else:
        point = tuple(center)
    api.set_origin(obj, point)
    # The pivot is the object origin. Putting that origin at world zero places
    # bottom_center on the ground or bounds_center at the origin.
    obj.location = (0.0, 0.0, 0.0)
    if apply:
        api.apply_transform(obj, location=False, rotation=True, scale=True)
    api.sync()
    box = api.bounds(obj, world_space=True, evaluated=False)
    return {"bounds": box, "location": [round(float(v), 6) for v in obj.location], "origin": origin}


def edit_mesh(
    target: str,
    action: str,
    *,
    select: dict[str, Any] | None = None,
    distance: float = 0.1,
    thickness: float = 0.1,
    depth: float = 0.0,
    offset: float = 0.05,
    segments: int = 1,
    axis: str = "X",
    direction: str = "X",
    plane_co: list[float] | None = None,
    plane_no: list[float] | None = None,
    clear_outer: bool = False,
    clear_inner: bool = False,
    split_mode: str = "island",
    normal_angle_deg: float = 1.0,
    merge_dist: float = 0.0,
    dimensions: list[float] | None = None,
    max_size: float | None = None,
    origin: str = "bounds_center",
    apply: bool = True,
) -> dict[str, Any]:
    """Edit one mesh. ``select`` filters faces before the operation."""
    if action not in EDIT_ACTIONS:
        raise ValueError(f"action must be one of {list(EDIT_ACTIONS)}, got {action!r}")
    obj = api.get_object(target)
    if action == "normalize":
        result = _normalize_object(
            obj,
            {"dimensions": dimensions, "max_size": max_size, "origin": origin, "apply": apply},
        )
        result.update({"name": obj.name, "action": action, "counts": _counts(obj.data)})
        return result

    mesh = _single_user_mesh(obj)
    before = _counts(mesh)
    bm = bmesh.new()
    created: list[str] = []
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        bm.verts.ensure_lookup_table()
        faces = _select_faces(obj, bm, select)
        selected = len(faces)
        if not faces and action != "symmetrize":
            raise ValueError(f"{obj.name!r} selection is empty")
        if action == "extrude":
            _extrude(bm, faces, _require_number("distance", distance))
        elif action == "inset":
            amount = _require_number("thickness", thickness)
            inset_depth = _require_number("depth", depth)
            if _boundary_edges(faces):
                bmesh.ops.inset_region(
                    bm,
                    faces=faces,
                    thickness=amount,
                    depth=inset_depth,
                    use_boundary=True,
                    use_even_offset=True,
                )
            else:
                # A closed selection has no boundary, so inset each face.
                bmesh.ops.inset_individual(
                    bm,
                    faces=faces,
                    thickness=amount,
                    depth=inset_depth,
                    use_even_offset=True,
                )
        elif action == "bevel":
            edges = list({edge for face in faces for edge in face.edges})
            if isinstance(segments, bool) or not isinstance(segments, int) or segments < 1:
                raise ValueError(f"segments must be an integer >= 1, got {segments!r}")
            bmesh.ops.bevel(
                bm,
                geom=edges,
                offset=_require_number("offset", offset),
                offset_type="OFFSET",
                segments=segments,
                profile=0.5,
                affect="EDGES",
                clamp_overlap=True,
            )
        elif action == "bridge":
            edges = _boundary_edges(faces)
            if len(edges) < 2:
                raise ValueError("bridge needs at least two boundary edges")
            bmesh.ops.bridge_loops(bm, edges=edges, use_pairs=True)
        elif action == "dissolve":
            bmesh.ops.dissolve_faces(bm, faces=faces, use_verts=True)
        elif action == "delete":
            bmesh.ops.delete(bm, geom=faces, context="FACES")
        elif action == "split":
            if split_mode not in _SPLIT_MODES:
                raise ValueError(f"split_mode must be one of {list(_SPLIT_MODES)}, got {split_mode!r}")
            groups = _split_groups(faces, split_mode, _require_number("normal_angle_deg", normal_angle_deg))
            created = _split_objects(obj, bm, groups)
        elif action == "mirror":
            if axis not in _MIRROR_AXES:
                raise ValueError(f"axis must be one of {list(_MIRROR_AXES)}, got {axis!r}")
            bmesh.ops.mirror(
                bm,
                geom=_geom(faces),
                matrix=Matrix.Identity(4),
                merge_dist=_require_number("merge_dist", merge_dist),
                axis=axis,
            )
        elif action == "symmetrize":
            if direction not in _SYMMETRY_DIRECTIONS:
                raise ValueError(f"direction must be one of {list(_SYMMETRY_DIRECTIONS)}, got {direction!r}")
            geom = _geom(faces) if faces else list(bm.verts) + list(bm.edges) + list(bm.faces)
            bmesh.ops.symmetrize(bm, input=geom, direction=direction, dist=max(_require_number("merge_dist", merge_dist), 1e-6))
        elif action == "bisect":
            co = _vec3(plane_co if plane_co is not None else (0.0, 0.0, 0.0), "plane_co")
            no = _vec3(plane_no if plane_no is not None else (1.0, 0.0, 0.0), "plane_no")
            if no.length <= 1e-8:
                raise ValueError("plane_no must be a non-zero direction")
            bmesh.ops.bisect_plane(
                bm,
                geom=_geom(faces),
                dist=1e-6,
                plane_co=co,
                plane_no=no,
                clear_outer=bool(clear_outer),
                clear_inner=bool(clear_inner),
            )
        _write(bm, mesh)
    finally:
        bm.free()
    return {
        "name": obj.name,
        "action": action,
        "selected_faces": selected,
        "before": before,
        "after": _counts(mesh),
        "created": created,
    }
