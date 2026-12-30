# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Voronoi fracture into separate meshes.

A closed source is cut by intersecting it with each Voronoi cell. The cell is
a convex solid built with ``bmesh.ops.bisect_plane`` and ``holes_fill``. The
intersection is the Exact Boolean solver already linked in this build. If that
solver returns an empty or open piece, the cell falls back to bisect and fill
on the source. Bisect plus fill alone is correct, but clipping the full mesh
once per cell is too slow for a dense mesh at 1,000 pieces.

An open source stays on the old path: each cell is the source clipped by
bisector planes, and the cuts are not filled.

Seeds land inside a closed mesh, or on the surface of an open mesh. The same
integer seed repeats the cuts. Callers may pass their own seed points in the
source object's local space.

A cell whose faces form several separate solids becomes one piece per solid.
A cavity shell stays with the solid that contains it, so the void is not
turned into an extra piece. Pieces are copied from the cut mesh and the other
shells are deleted, which keeps vertex groups, colour attributes, custom
normals, seams, sharp edges, and UVs. The source object stays. Pieces keep
its materials and parent, and the world position does not change. Cut faces
are tagged on the cell, or on the fill faces of the bisect fallback, and use
their own material slot.
"""

from __future__ import annotations

import random
from typing import Any

import blinder
import bmesh
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from . import api

_PROP = "blinder_fracture"
_CUT = "blinder_cut"
MAX_PIECES = 1000
# Cells whose Exact result was empty or open and used bisect plus fill.
FALLBACK_CELLS = 0


def fracture_mesh(
    name: str,
    *,
    count: int | None = None,
    seed: int = 0,
    seeds: list | None = None,
    cut_material: str | None = None,
) -> dict[str, Any]:
    """Split one mesh into Voronoi pieces. The same seed repeats the cuts."""
    global FALLBACK_CELLS
    FALLBACK_CELLS = 0
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("'seed' must be an integer >= 0")
    if cut_material is not None and (not isinstance(cut_material, str) or not cut_material.strip()):
        raise ValueError("'cut_material' must be a non-empty material name")
    source = api.get_object(name)
    mesh = api._require_mesh(source)
    if len(mesh.polygons) == 0:
        raise ValueError(f"{source.name!r} has no faces")

    caller_seeds = _parse_seeds(seeds)
    if caller_seeds is not None:
        if count is not None and count != len(caller_seeds):
            raise ValueError("'count' must match the number of seed points")
        points = caller_seeds
        count = len(points)
    else:
        if count is None:
            count = 6
        if isinstance(count, bool) or not isinstance(count, int) or not 2 <= count <= MAX_PIECES:
            raise ValueError(f"'count' must be an integer from 2 to {MAX_PIECES}")
        points = None

    if not 2 <= count <= MAX_PIECES:
        raise ValueError(f"fracture needs 2 to {MAX_PIECES} seed points")

    closed_source = _mesh_closed(mesh)
    source_materials = list(mesh.materials)
    existing = set(blinder.data.objects.keys())
    base = bmesh.new()
    created: list[blinder.types.Object] = []
    finished = False
    try:
        base.from_mesh(mesh)
        base.normal_update()
        if closed_source:
            _mark_faces(base, 0)
        if points is None:
            rng = random.Random(seed)
            points = _sample_seeds(base, count, rng, closed_source)
        pieces: list[dict[str, Any]] = []
        islands_split = 0
        volume = 0.0
        all_closed = True
        for index, own in enumerate(points):
            cell_bm = _clip_cell(
                base,
                points,
                index,
                own,
                fill=closed_source,
                materials=source_materials,
                groups=[group.name for group in source.vertex_groups],
            )
            try:
                islands = _split_islands(cell_bm)
            finally:
                cell_bm.free()
            if len(islands) > 1:
                islands_split += len(islands) - 1
            for island_index, island in enumerate(islands):
                try:
                    if len(island.faces) == 0:
                        continue
                    piece_closed = _bmesh_closed(island)
                    if closed_source and piece_closed:
                        signed = island.calc_volume(signed=True)
                        if signed < 0.0:
                            bmesh.ops.reverse_faces(island, faces=list(island.faces))
                            signed = island.calc_volume(signed=True)
                        volume += signed
                    elif not piece_closed:
                        all_closed = False
                    suffix = f"{index}" if len(islands) == 1 else f"{index}_{island_index}"
                    obj = _new_piece(
                        source,
                        f"{source.name}_fracture_{suffix}",
                        island,
                        closed_source,
                        cut_material,
                        [group.name for group in source.vertex_groups],
                        created,
                    )
                finally:
                    island.free()
                pieces.append(
                    {
                        "name": obj.name,
                        "vertices": len(obj.data.vertices),
                        "faces": len(obj.data.polygons),
                        "seed": [round(float(v), 6) for v in own],
                    }
                )
        if len(pieces) < 2:
            raise RuntimeError(f"Voronoi fracture of {source.name!r} produced {len(pieces)} piece(s)")
        finished = True
    finally:
        base.free()
        if not finished:
            _remove_created_pieces(created)
            _remove_boolean_temps()
            _remove_source_pieces(source, existing)

    source_volume = _mesh_volume(mesh) if closed_source else None
    result: dict[str, Any] = {
        "source": source.name,
        "count": count,
        "requested": count,
        "made": len(pieces),
        "seed": seed,
        "closed": bool(closed_source and all_closed),
        "islands_split": islands_split,
        "pieces": pieces,
    }
    if closed_source and source_volume is not None:
        result["source_volume"] = round(float(source_volume), 6)
        result["volume"] = round(float(volume), 6)
        result["volume_delta"] = round(float(volume - source_volume), 6)
    else:
        result["source_volume"] = None
        result["volume"] = None
        result["volume_delta"] = None
    return result


def _parse_seeds(seeds: list | None) -> list[Vector] | None:
    if seeds is None:
        return None
    if not isinstance(seeds, list) or len(seeds) < 2:
        raise ValueError("'seeds' must be a list of at least 2 points")
    if len(seeds) > MAX_PIECES:
        raise ValueError(f"'seeds' can contain at most {MAX_PIECES} points")
    points: list[Vector] = []
    for index, item in enumerate(seeds):
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            raise ValueError(f"'seeds[{index}]' must be three numbers")
        coords = []
        for value in item:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"'seeds[{index}]' must be three numbers")
            coords.append(float(value))
        points.append(Vector(coords))
    return points


def _bounds(bm: bmesh.types.BMesh) -> tuple[Vector, Vector]:
    coords = [vert.co for vert in bm.verts]
    low = Vector((min(co.x for co in coords), min(co.y for co in coords), min(co.z for co in coords)))
    high = Vector((max(co.x for co in coords), max(co.y for co in coords), max(co.z for co in coords)))
    return low, high


def _mesh_closed(mesh: blinder.types.Mesh) -> bool:
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        return _bmesh_closed(bm)
    finally:
        bm.free()


def _bmesh_closed(bm: bmesh.types.BMesh) -> bool:
    if not bm.faces or not bm.edges:
        return False
    return all((not edge.is_boundary) and len(edge.link_faces) == 2 for edge in bm.edges)


def _mesh_volume(mesh: blinder.types.Mesh) -> float:
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        return abs(bm.calc_volume(signed=True))
    finally:
        bm.free()


def _ray_epsilon(bm: bmesh.types.BMesh) -> float:
    low, high = _bounds(bm)
    return max((high - low).length * 1e-6, 1e-12)


def _inside(bvh: BVHTree, point: Vector, epsilon: float) -> bool:
    direction = Vector((1.0, 0.013, 0.007)).normalized()
    origin = point.copy()
    hits = 0
    for _ in range(128):
        hit = bvh.ray_cast(origin, direction)
        if hit[0] is None:
            break
        hits += 1
        origin = hit[0] + direction * epsilon
    return hits % 2 == 1


def _sample_seeds(bm: bmesh.types.BMesh, count: int, rng: random.Random, closed: bool) -> list[Vector]:
    if closed:
        low, high = _bounds(bm)
        bvh = BVHTree.FromBMesh(bm)
        epsilon = _ray_epsilon(bm)
        points: list[Vector] = []
        attempts = 0
        limit = max(2000, count * 400)
        while len(points) < count and attempts < limit:
            attempts += 1
            point = Vector(
                (
                    rng.uniform(low.x, high.x),
                    rng.uniform(low.y, high.y),
                    rng.uniform(low.z, high.z),
                )
            )
            if _inside(bvh, point, epsilon):
                points.append(point)
        if len(points) < count:
            raise RuntimeError(f"could not place {count} seeds inside the closed mesh")
        return points

    bm.faces.ensure_lookup_table()
    faces = list(bm.faces)
    areas = [max(face.calc_area(), 0.0) for face in faces]
    total = sum(areas)
    if total <= 0.0:
        raise ValueError("open mesh has no face area to place seeds")
    points = []
    for _ in range(count):
        pick = rng.uniform(0.0, total)
        chosen = faces[-1]
        for face, area in zip(faces, areas):
            pick -= area
            if pick <= 0.0:
                chosen = face
                break
        points.append(_sample_face(chosen, rng))
    return points


def _sample_face(face: bmesh.types.BMFace, rng: random.Random) -> Vector:
    verts = [vert.co.copy() for vert in face.verts]
    if len(verts) < 3:
        return verts[0].copy()
    # Fan from the first vertex, then a uniform sample in the chosen triangle.
    span = 0.0
    triangles = []
    for index in range(1, len(verts) - 1):
        area = (verts[index] - verts[0]).cross(verts[index + 1] - verts[0]).length * 0.5
        triangles.append((verts[0], verts[index], verts[index + 1], area))
        span += area
    pick = rng.uniform(0.0, span) if span > 0.0 else 0.0
    a, b, c = verts[0], verts[1], verts[2]
    for tri in triangles:
        pick -= tri[3]
        if pick <= 0.0:
            a, b, c = tri[0], tri[1], tri[2]
            break
    u = rng.random()
    v = rng.random()
    if u + v > 1.0:
        u = 1.0 - u
        v = 1.0 - v
    return a + (b - a) * u + (c - a) * v


def _clip_cell(
    base: bmesh.types.BMesh,
    seeds: list[Vector],
    index: int,
    own: Vector,
    *,
    fill: bool,
    materials: list,
    groups: list[str],
) -> bmesh.types.BMesh:
    if fill:
        return _closed_cell(base, seeds, index, own, materials, groups)
    return _open_cell(base, seeds, index, own)


def _cut_layer(bm: bmesh.types.BMesh, *, create: bool) -> Any:
    layer = bm.faces.layers.int.get(_CUT)
    if layer is None and create:
        layer = bm.faces.layers.int.new(_CUT)
    return layer


def _mark_faces(bm: bmesh.types.BMesh, value: int) -> None:
    layer = _cut_layer(bm, create=True)
    bm.faces.ensure_lookup_table()
    for face in bm.faces:
        face[layer] = value


def _bisect_fill(bm: bmesh.types.BMesh, plane_co: Vector, plane_no: Vector, fill: bool) -> None:
    geom = list(bm.verts) + list(bm.edges) + list(bm.faces)
    if not geom:
        return
    bmesh.ops.bisect_plane(
        bm,
        geom=geom,
        dist=1e-6,
        plane_co=plane_co,
        plane_no=plane_no,
        clear_inner=True,
        clear_outer=False,
    )
    if fill:
        boundary = [edge for edge in bm.edges if edge.is_boundary]
        if boundary:
            bm.faces.ensure_lookup_table()
            before = set(bm.faces)
            bmesh.ops.holes_fill(bm, edges=boundary, sides=0)
            bm.faces.ensure_lookup_table()
            layer = _cut_layer(bm, create=True)
            for face in bm.faces:
                if face not in before:
                    face[layer] = 1


def _open_cell(base: bmesh.types.BMesh, seeds: list[Vector], index: int, own: Vector) -> bmesh.types.BMesh:
    piece = base.copy()
    order = sorted(
        (other for other in range(len(seeds)) if other != index),
        key=lambda other: (seeds[other] - own).length_squared,
    )
    for other_index in order:
        other = seeds[other_index]
        delta = own - other
        if delta.length <= 1e-8:
            continue
        if piece.verts:
            radius = max((vert.co - own).length for vert in piece.verts)
            if radius <= delta.length * 0.5 + 1e-6:
                break
        _bisect_fill(piece, (own + other) * 0.5, delta.normalized(), fill=False)
        if not piece.faces:
            break
    return piece


def _closed_cell(
    base: bmesh.types.BMesh,
    seeds: list[Vector],
    index: int,
    own: Vector,
    materials: list,
    groups: list[str],
) -> bmesh.types.BMesh:
    global FALLBACK_CELLS
    low, high = _bounds(base)
    pad = 0.01 * max((high - low).length, 1.0)
    cell = bmesh.new()
    bmesh.ops.create_cube(cell, size=1.0)
    for vert in cell.verts:
        vert.co.x = (low.x - pad) if vert.co.x < 0.0 else (high.x + pad)
        vert.co.y = (low.y - pad) if vert.co.y < 0.0 else (high.y + pad)
        vert.co.z = (low.z - pad) if vert.co.z < 0.0 else (high.z + pad)
    order = sorted(
        (other for other in range(len(seeds)) if other != index),
        key=lambda other: (seeds[other] - own).length_squared,
    )
    for other_index in order:
        other = seeds[other_index]
        delta = own - other
        if delta.length <= 1e-8:
            continue
        if cell.verts:
            radius = max((vert.co - own).length for vert in cell.verts)
            if radius <= delta.length * 0.5 + 1e-6:
                break
        _bisect_fill(cell, (own + other) * 0.5, delta.normalized(), fill=True)
        if not cell.faces:
            break
    if not cell.faces:
        cell.free()
        return bmesh.new()
    bmesh.ops.recalc_face_normals(cell, faces=list(cell.faces))
    # Every face of the finished cell is a cut boundary. The Boolean copies
    # that tag onto the faces it takes from the cell.
    _mark_faces(cell, 1)
    _mark_faces(base, 0)
    try:
        result = _intersect_exact(base, cell, materials, groups)
        if result.faces and _bmesh_closed(result):
            return result
        result.free()
        FALLBACK_CELLS += 1
        # Exact can return an empty mesh on some closed inputs. Bisect and fill
        # the source itself for that cell so the piece stays closed.
        return _bisect_source(base, seeds, index, own)
    finally:
        cell.free()


def _bisect_source(base: bmesh.types.BMesh, seeds: list[Vector], index: int, own: Vector) -> bmesh.types.BMesh:
    piece = base.copy()
    _mark_faces(piece, 0)
    order = sorted(
        (other for other in range(len(seeds)) if other != index),
        key=lambda other: (seeds[other] - own).length_squared,
    )
    for other_index in order:
        other = seeds[other_index]
        delta = own - other
        if delta.length <= 1e-8:
            continue
        if piece.verts:
            radius = max((vert.co - own).length for vert in piece.verts)
            if radius <= delta.length * 0.5 + 1e-6:
                break
        _bisect_fill(piece, (own + other) * 0.5, delta.normalized(), fill=True)
        if not piece.faces:
            break
    return piece


def _intersect_exact(
    base: bmesh.types.BMesh,
    cell: bmesh.types.BMesh,
    materials: list,
    groups: list[str],
) -> bmesh.types.BMesh:
    source_mesh = None
    cell_mesh = None
    source_obj = None
    cell_obj = None
    result = None
    try:
        source_mesh = blinder.data.meshes.new("_blinder_fracture_source")
        cell_mesh = blinder.data.meshes.new("_blinder_fracture_cell")
        base.to_mesh(source_mesh)
        cell.to_mesh(cell_mesh)
        for material in materials:
            source_mesh.materials.append(material)
        source_obj = blinder.data.objects.new("_blinder_fracture_source", source_mesh)
        cell_obj = blinder.data.objects.new("_blinder_fracture_cell", cell_mesh)
        for name in groups:
            source_obj.vertex_groups.new(name=name)
        collection = blinder.context.scene.collection
        collection.objects.link(source_obj)
        collection.objects.link(cell_obj)
        source_obj.matrix_world = Matrix.Identity(4)
        cell_obj.matrix_world = Matrix.Identity(4)
        mod = source_obj.modifiers.new(name="BlinderFracture", type="BOOLEAN")
        mod.operation = "INTERSECT"
        mod.solver = "EXACT"
        mod.object = cell_obj
        api.apply_modifier(source_obj, mod.name)
        result = bmesh.new()
        result.from_mesh(source_obj.data)
        owned = result
        result = None
        return owned
    finally:
        if result is not None:
            result.free()
        _remove_boolean_temps(source_obj, cell_obj, source_mesh, cell_mesh)


def _components(bm: bmesh.types.BMesh) -> list[list[bmesh.types.BMFace]]:
    bm.faces.ensure_lookup_table()
    remaining = set(bm.faces)
    groups: list[list[bmesh.types.BMFace]] = []
    while remaining:
        start = remaining.pop()
        stack = [start]
        faces = [start]
        while stack:
            face = stack.pop()
            for edge in face.edges:
                for other in edge.link_faces:
                    if other in remaining:
                        remaining.remove(other)
                        stack.append(other)
                        faces.append(other)
        groups.append(faces)
    return groups


def _faces_closed(faces: list[bmesh.types.BMFace]) -> bool:
    owned = set(faces)
    if not owned:
        return False
    for face in faces:
        for edge in face.edges:
            linked = [other for other in edge.link_faces if other in owned]
            if len(linked) != 2:
                return False
    return True


def _faces_volume(faces: list[bmesh.types.BMFace]) -> float:
    volume = 0.0
    for face in faces:
        verts = face.verts
        if len(verts) < 3:
            continue
        origin = verts[0].co
        for index in range(1, len(verts) - 1):
            volume += origin.dot(verts[index].co.cross(verts[index + 1].co))
    return volume / 6.0


def _shell_point(faces: list[bmesh.types.BMFace]) -> Vector:
    """A point on the shell: the centre of its first face."""
    face = faces[0]
    total = Vector((0.0, 0.0, 0.0))
    for vert in face.verts:
        total += vert.co
    return total / max(len(face.verts), 1)


def _faces_centroid(faces: list[bmesh.types.BMFace]) -> Vector:
    coords = [vert.co for face in faces for vert in face.verts]
    total = Vector((0.0, 0.0, 0.0))
    for co in coords:
        total += co
    return total / max(len(coords), 1)


def _centroid_inside(faces: list[bmesh.types.BMFace], point: Vector) -> bool:
    shell = bmesh.new()
    try:
        mapping: dict[bmesh.types.BMVert, bmesh.types.BMVert] = {}
        for face in faces:
            verts = []
            for vert in face.verts:
                if vert not in mapping:
                    mapping[vert] = shell.verts.new(vert.co)
                verts.append(mapping[vert])
            try:
                shell.faces.new(verts)
            except ValueError:
                continue
        if not shell.faces:
            return False
        bvh = BVHTree.FromBMesh(shell)
        return _inside(bvh, point, _ray_epsilon(shell))
    finally:
        shell.free()


def _group_closed_shells(shells: list[list[bmesh.types.BMFace]]) -> list[set[int]]:
    solids: list[dict[str, Any]] = []
    cavities: list[dict[str, Any]] = []
    for faces in shells:
        item = {
            "faces": faces,
            "volume": _faces_volume(faces),
            "centroid": _faces_centroid(faces),
        }
        if item["volume"] < 0.0:
            cavities.append(item)
        else:
            solids.append(item)
    for cavity in cavities:
        # The cavity centroid can sit inside a loose solid that happens to
        # occupy the void. A point on the cavity shell itself lies on the
        # wall of the solid that owns the cavity, not in that loose solid.
        probe = _shell_point(cavity["faces"])
        hosts = [solid for solid in solids if _centroid_inside(solid["faces"], probe)]
        if hosts:
            host = min(hosts, key=lambda solid: abs(solid["volume"]))
            host["faces"] = list(host["faces"]) + list(cavity["faces"])
        else:
            solids.append(cavity)
    groups: list[set[int]] = []
    for solid in solids:
        groups.append({face.index for face in solid["faces"]})
    return groups


def _extract_faces(bm: bmesh.types.BMesh, keep: set[int]) -> bmesh.types.BMesh:
    piece = bm.copy()
    piece.faces.ensure_lookup_table()
    piece.faces.index_update()
    drop = [face for face in piece.faces if face.index not in keep]
    if drop:
        bmesh.ops.delete(piece, geom=drop, context="FACES")
    loose = [vert for vert in piece.verts if not vert.link_faces]
    if loose:
        bmesh.ops.delete(piece, geom=loose, context="VERTS")
    piece.normal_update()
    return piece


def _split_islands(bm: bmesh.types.BMesh) -> list[bmesh.types.BMesh]:
    bm.faces.ensure_lookup_table()
    bm.faces.index_update()
    closed_shells: list[list[bmesh.types.BMFace]] = []
    groups: list[set[int]] = []
    for faces in _components(bm):
        if _faces_closed(faces):
            closed_shells.append(faces)
        else:
            groups.append({face.index for face in faces})
    groups.extend(_group_closed_shells(closed_shells))
    if not groups:
        return []
    return [_extract_faces(bm, keep) for keep in groups]


def _remove_created_pieces(objects: list[blinder.types.Object]) -> None:
    """Delete pieces a failed or timed-out fracture already linked into the scene."""
    for obj in objects:
        mesh = obj.data if obj.name in blinder.data.objects else None
        if obj.name in blinder.data.objects:
            blinder.data.objects.remove(obj, do_unlink=True)
        if mesh is not None and mesh.users == 0:
            blinder.data.meshes.remove(mesh)


def _remove_source_pieces(source: blinder.types.Object, existing: set[str]) -> None:
    """Drop any piece tagged for this source that a timeout left behind."""
    leftovers = [
        obj
        for obj in list(blinder.data.objects)
        if obj.name not in existing and obj != source and obj.get(_PROP) == source.name
    ]
    _remove_created_pieces(leftovers)


def _alive_name(id_block) -> str | None:
    if id_block is None:
        return None
    try:
        return id_block.name
    except ReferenceError:
        return None


def _remove_boolean_temps(
    source_obj=None,
    cell_obj=None,
    source_mesh=None,
    cell_mesh=None,
) -> None:
    """Remove the temporary Exact Boolean objects and meshes, including after a timeout."""
    mesh_names = []
    for obj in (source_obj, cell_obj):
        obj_name = _alive_name(obj)
        if obj_name is None:
            continue
        live = blinder.data.objects.get(obj_name)
        if live is None:
            continue
        mesh_name = _alive_name(live.data)
        if mesh_name:
            mesh_names.append(mesh_name)
        blinder.data.objects.remove(live, do_unlink=True)
    for mesh in (source_mesh, cell_mesh):
        mesh_name = _alive_name(mesh)
        if mesh_name:
            mesh_names.append(mesh_name)
    for name in ("_blinder_fracture_source", "_blinder_fracture_cell"):
        live = blinder.data.objects.get(name)
        if live is not None:
            mesh_name = _alive_name(live.data)
            if mesh_name:
                mesh_names.append(mesh_name)
            blinder.data.objects.remove(live, do_unlink=True)
        mesh_names.append(name)
    for mesh_name in mesh_names:
        mesh = blinder.data.meshes.get(mesh_name)
        if mesh is not None and mesh.users == 0:
            blinder.data.meshes.remove(mesh)


def _new_piece(
    source: blinder.types.Object,
    name: str,
    bm: bmesh.types.BMesh,
    closed_source: bool,
    cut_material: str | None,
    groups: list[str],
    created: list | None = None,
) -> blinder.types.Object:
    cut_flags: list[int] = []
    if closed_source:
        layer = _cut_layer(bm, create=False)
        bm.faces.ensure_lookup_table()
        cut_flags = [int(face[layer]) for face in bm.faces] if layer is not None else [0] * len(bm.faces)
    mesh = blinder.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(mesh)
    mesh.update()
    if _CUT in mesh.attributes:
        mesh.attributes.remove(mesh.attributes[_CUT])
    for material in source.data.materials:
        mesh.materials.append(material)
    cut_slot = len(mesh.materials)
    cut = _cut_material(source, cut_material)
    mesh.materials.append(cut)
    if closed_source and len(cut_flags) == len(mesh.polygons):
        for poly, flag in zip(mesh.polygons, cut_flags):
            if flag:
                poly.material_index = cut_slot
    obj = blinder.data.objects.new(name, mesh)
    for group_name in groups:
        obj.vertex_groups.new(name=group_name)
    collection = source.users_collection[0] if source.users_collection else blinder.context.scene.collection
    collection.objects.link(obj)
    if created is not None:
        created.append(obj)
    world = source.matrix_world.copy()
    if source.parent is not None:
        obj.parent = source.parent
        obj.matrix_parent_inverse = source.matrix_parent_inverse.copy()
    obj.matrix_world = world
    obj[_PROP] = source.name
    return obj


def _cut_material(source: blinder.types.Object, cut_material: str | None) -> blinder.types.Material | None:
    if cut_material:
        material = blinder.data.materials.get(cut_material)
        if material is None:
            material = blinder.data.materials.new(cut_material)
        return material
    if source.data.materials:
        return source.data.materials[0]
    return None
