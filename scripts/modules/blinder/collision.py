# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Collision proxy meshes.

glTF profiles in this build write ordinary meshes. They do not write
``KHR_implicit_shapes`` or ``KHR_physics_rigid_bodies``. USD profiles write
``UsdGeomMesh``. They do not apply ``UsdPhysics.CollisionAPI``. Those schemas
are a later physics-export step. A proxy made here is a mesh in the same
collection, with the source object's world matrix, ``hide_render`` set, and
custom property ``blinder_collision`` set to ``hull``, ``box``, ``sphere``, or
``capsule``.

``hull`` is one convex hull per face island. The agent build leaves Bullet out, so
``bmesh.ops.convex_hull`` and the Geometry Nodes convex-hull node are not
compiled. The hull below is computed directly from the island vertices.
``box`` is the island's axis-aligned bounding box. ``sphere`` is centered on
that box and reaches the farthest island vertex. ``capsule`` uses the longest
box axis. Its radius is the enclosing circle of the other two extents, and it
falls back to the bounding sphere when that circle is longer than the axis.
"""

from __future__ import annotations

import math
from typing import Any

import blinder
import bmesh
from mathutils import Matrix, Vector

from . import api

COLLISION_KINDS = ("hull", "box", "sphere", "capsule")
_PROP = "blinder_collision"


def _islands(mesh: blinder.types.Mesh) -> list[list[int]]:
    faces: list[set[int]] = []
    for poly in mesh.polygons:
        faces.append(set(poly.vertices))
    remaining = set(range(len(faces)))
    islands: list[list[int]] = []
    while remaining:
        start = remaining.pop()
        stack = [start]
        verts: set[int] = set(faces[start])
        while stack:
            face = stack.pop()
            members = faces[face]
            for other in list(remaining):
                if members & faces[other]:
                    remaining.remove(other)
                    stack.append(other)
                    verts.update(faces[other])
        islands.append(sorted(verts))
    islands.sort(key=len, reverse=True)
    return islands


def _bounds(coords: list[Vector]) -> tuple[Vector, Vector]:
    low = Vector((min(c.x for c in coords), min(c.y for c in coords), min(c.z for c in coords)))
    high = Vector((max(c.x for c in coords), max(c.y for c in coords), max(c.z for c in coords)))
    return low, high


def _new_object(source: blinder.types.Object, name: str, bm: bmesh.types.BMesh, kind: str) -> blinder.types.Object:
    mesh = blinder.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(mesh)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    obj.matrix_world = source.matrix_world.copy()
    collection = source.users_collection[0] if source.users_collection else blinder.context.scene.collection
    collection.objects.link(obj)
    obj.hide_render = True
    obj[_PROP] = kind
    return obj


def _box_bmesh(low: Vector, high: Vector) -> bmesh.types.BMesh:
    xs = (low.x, high.x)
    ys = (low.y, high.y)
    zs = (low.z, high.z)
    bm = bmesh.new()
    verts = [bm.verts.new((x, y, z)) for x in xs for y in ys for z in zs]
    bm.verts.ensure_lookup_table()
    # Corner order is x-major, then y, then z: 0 (0,0,0), 1 (0,0,1), 2 (0,1,0), 3 (0,1,1),
    # 4 (1,0,0), 5 (1,0,1), 6 (1,1,0), 7 (1,1,1).
    quads = (
        (0, 2, 3, 1),
        (4, 5, 7, 6),
        (0, 1, 5, 4),
        (2, 6, 7, 3),
        (0, 4, 6, 2),
        (1, 3, 7, 5),
    )
    for quad in quads:
        bm.faces.new([verts[i] for i in quad])
    return bm


def _sphere_bmesh(center: Vector, radius: float) -> bmesh.types.BMesh:
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(
        bm,
        u_segments=16,
        v_segments=8,
        radius=1.0,
        matrix=Matrix.Translation(center) @ Matrix.Scale(max(radius, 1e-6), 4),
        calc_uvs=False,
    )
    return bm


def _capsule_bmesh(low: Vector, high: Vector) -> tuple[bmesh.types.BMesh, float]:
    extent = high - low
    axis = max(range(3), key=lambda index: float(extent[index]))
    others = [index for index in range(3) if index != axis]
    cross = 0.5 * math.hypot(float(extent[others[0]]), float(extent[others[1]]))
    length = float(extent[axis])
    center = (low + high) * 0.5
    if length <= 2.0 * cross + 1e-8:
        diagonal = 0.5 * extent.length
        return _sphere_bmesh(center, diagonal), diagonal
    radius = cross
    half_cyl = 0.5 * (length - 2.0 * radius)
    axes = [Vector((1.0, 0.0, 0.0)), Vector((0.0, 1.0, 0.0)), Vector((0.0, 0.0, 1.0))]
    z_axis = axes[axis]
    x_axis = axes[(axis + 1) % 3]
    y_axis = z_axis.cross(x_axis)
    rotation = Matrix((x_axis, y_axis, z_axis)).transposed().to_4x4()
    bm = bmesh.new()
    rings: list[list[bmesh.types.BMVert]] = []
    segments = 12
    hemi = 4
    samples = []
    for step in range(hemi + 1):
        angle = math.pi * 0.5 * (step / hemi)
        samples.append((-half_cyl - radius * math.cos(angle), radius * math.sin(angle)))
    for step in range(1, hemi + 1):
        angle = math.pi * 0.5 * (step / hemi)
        samples.append((half_cyl + radius * math.sin(angle), radius * math.cos(angle)))
    for z_pos, ring_radius in samples:
        ring = []
        for seg in range(segments):
            theta = 2.0 * math.pi * seg / segments
            local = Vector((ring_radius * math.cos(theta), ring_radius * math.sin(theta), z_pos))
            ring.append(bm.verts.new(center + rotation @ local))
        rings.append(ring)
    for ring_index in range(len(rings) - 1):
        for seg in range(segments):
            nxt = (seg + 1) % segments
            bm.faces.new(
                (
                    rings[ring_index][seg],
                    rings[ring_index][nxt],
                    rings[ring_index + 1][nxt],
                    rings[ring_index + 1][seg],
                )
            )
    return bm, radius


def _orient(a: Vector, b: Vector, c: Vector, p: Vector) -> float:
    ab = b - a
    ac = c - a
    ap = p - a
    return float(ab.dot(ac.cross(ap)))


def _unique_points(coords: list[Vector]) -> list[Vector]:
    unique: list[Vector] = []
    for co in coords:
        if all((co - other).length > 1e-7 for other in unique):
            unique.append(co.copy())
    return unique


def _planar_bmesh(pts: list[Vector]) -> bmesh.types.BMesh:
    origin = pts[0]
    normal = Vector((0.0, 0.0, 1.0))
    for second in pts[1:]:
        for third in pts[1:]:
            trial = (second - origin).cross(third - origin)
            if trial.length > 1e-8:
                normal = trial.normalized()
                break
        else:
            continue
        break
    tangent = Vector((1.0, 0.0, 0.0)) if abs(float(normal.z)) < 0.9 else Vector((0.0, 1.0, 0.0))
    x_axis = tangent.cross(normal).normalized()
    y_axis = normal.cross(x_axis).normalized()
    flat = [((co - origin).dot(x_axis), (co - origin).dot(y_axis)) for co in pts]

    def cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    order = sorted(range(len(flat)), key=lambda index: flat[index])
    def chain(seq: list[int]) -> list[int]:
        out: list[int] = []
        for index in seq:
            while len(out) >= 2 and cross(flat[out[-2]], flat[out[-1]], flat[index]) <= 1e-10:
                out.pop()
            out.append(index)
        return out
    lower = chain(order)
    upper = chain(list(reversed(order)))
    loop = lower[:-1] + upper[:-1]
    bm = bmesh.new()
    verts = [bm.verts.new(pts[index]) for index in loop]
    if len(verts) >= 3:
        try:
            bm.faces.new(verts)
        except ValueError:
            for index in range(1, len(verts) - 1):
                bm.faces.new((verts[0], verts[index], verts[index + 1]))
    return bm


def _hull_bmesh(coords: list[Vector]) -> bmesh.types.BMesh:
    pts = _unique_points(coords)
    if len(pts) < 3:
        raise ValueError("a convex hull needs at least 3 vertices")
    i0 = min(range(len(pts)), key=lambda index: (pts[index].x, pts[index].y, pts[index].z))
    i1 = max(range(len(pts)), key=lambda index: (pts[index] - pts[i0]).length_squared)
    i2 = max(range(len(pts)), key=lambda index: ((pts[index] - pts[i0]).cross(pts[i1] - pts[i0])).length)
    i3 = max(range(len(pts)), key=lambda index: abs(_orient(pts[i0], pts[i1], pts[i2], pts[index])))
    if abs(_orient(pts[i0], pts[i1], pts[i2], pts[i3])) <= 1e-8:
        return _planar_bmesh(pts)
    order = [i0, i1, i2, i3] + [index for index in range(len(pts)) if index not in {i0, i1, i2, i3}]
    pts = [pts[index] for index in order]
    faces = [[0, 1, 2], [0, 2, 3], [0, 3, 1], [1, 3, 2]]
    for face, inside in zip(faces, (3, 1, 2, 0)):
        if _orient(pts[face[0]], pts[face[1]], pts[face[2]], pts[inside]) > 0.0:
            face[0], face[1] = face[1], face[0]
    for point in range(4, len(pts)):
        visible = [
            index
            for index, face in enumerate(faces)
            if _orient(pts[face[0]], pts[face[1]], pts[face[2]], pts[point]) > 1e-8
        ]
        if not visible:
            continue
        edges: dict[tuple[int, int], int] = {}
        for index in visible:
            a, b, c = faces[index]
            for edge in ((a, b), (b, c), (c, a)):
                edges[edge] = edges.get(edge, 0) + 1
        horizon = [edge for edge, count in edges.items() if count == 1 and edges.get((edge[1], edge[0]), 0) == 0]
        for index in sorted(visible, reverse=True):
            faces.pop(index)
        for a, b in horizon:
            faces.append([a, b, point])
    bm = bmesh.new()
    verts = [bm.verts.new(co) for co in pts]
    bm.verts.ensure_lookup_table()
    for a, b, c in faces:
        try:
            bm.faces.new((verts[a], verts[b], verts[c]))
        except ValueError:
            continue
    used = {vert for face in bm.faces for vert in face.verts}
    loose = [vert for vert in bm.verts if vert not in used]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")
    return bm


def _proxy_for_island(
    source: blinder.types.Object,
    coords: list[Vector],
    kind: str,
    name: str,
) -> dict[str, Any]:
    low, high = _bounds(coords)
    center = (low + high) * 0.5
    radius = 0.0
    if kind == "hull":
        if len(coords) < 3:
            raise ValueError(f"{source.name!r} island has fewer than 3 vertices for a convex hull")
        bm = _hull_bmesh(coords)
    elif kind == "box":
        bm = _box_bmesh(low, high)
    elif kind == "sphere":
        radius = max((co - center).length for co in coords)
        bm = _sphere_bmesh(center, radius)
    elif kind == "capsule":
        bm, radius = _capsule_bmesh(low, high)
    else:
        bm = None
        raise ValueError(f"kind must be one of {list(COLLISION_KINDS)}, got {kind!r}")
    try:
        obj = _new_object(source, name, bm, kind)
    finally:
        bm.free()
    return {
        "name": obj.name,
        "kind": kind,
        "vertices": len(obj.data.vertices),
        "faces": len(obj.data.polygons),
        "hide_render": bool(obj.hide_render),
        "radius": round(radius, 6),
        "bounds_min": [round(v, 6) for v in low],
        "bounds_max": [round(v, 6) for v in high],
    }


def make_collision_proxies(target: str, kinds: list[str] | tuple[str, ...] | None = None) -> dict[str, Any]:
    """Create proxy meshes for one object. Kinds default to hull, box, sphere, and capsule."""
    requested = list(COLLISION_KINDS if not kinds else kinds)
    if not requested:
        raise ValueError("kinds must not be empty")
    unknown = [kind for kind in requested if kind not in COLLISION_KINDS]
    if unknown:
        raise ValueError(f"kinds must be chosen from {list(COLLISION_KINDS)}, got {unknown!r}")
    obj = api.get_object(target)
    mesh = api._require_mesh(obj)
    if len(mesh.polygons) == 0:
        raise ValueError(f"{obj.name!r} has no faces")
    islands = _islands(mesh)
    created: list[dict[str, Any]] = []
    for kind in requested:
        for index, vert_ids in enumerate(islands):
            suffix = f"_{index}" if len(islands) > 1 else ""
            name = f"{obj.name}_{kind}{suffix}"
            coords = [mesh.vertices[vid].co.copy() for vid in vert_ids]
            created.append(_proxy_for_island(obj, coords, kind, name))
    return {
        "source": obj.name,
        "islands": len(islands),
        "proxies": created,
        "note": (
            "Proxies are meshes. glTF profiles do not write KHR_implicit_shapes, "
            "and USD profiles do not write UsdPhysics collision APIs."
        ),
    }
