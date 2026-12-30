# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Collision proxy meshes.

A proxy is a mesh in the same collection, with the source object's world
matrix, ``hide_render`` set, and custom property ``blinder_collision`` set to
``hull``, ``box``, ``sphere``, or ``capsule``. ``blinder_physics`` stores the
mass, diagonal inertia, and primitive fit. Export writes those onto the file:
glTF gains ``KHR_implicit_shapes`` and ``KHR_physics_rigid_bodies``, and USD
gains ``PhysicsCollisionAPI``, ``PhysicsRigidBodyAPI``, and ``PhysicsMassAPI``
without requiring ``pxr.UsdPhysics`` on older installations.

``coacd`` runs CoACD (MIT) and writes one convex mesh per part, capped by
``max_hulls``. The build leaves OpenVDB out, so a non-manifold mesh is an error
rather than a voxel preprocess. ``hull`` is one convex hull per face island. The agent build leaves Bullet out, so
``bmesh.ops.convex_hull`` and the Geometry Nodes convex-hull node are not
compiled. The hull below is computed directly from the island vertices.
``box`` is the island's axis-aligned bounding box. ``sphere`` is centered on
that box and reaches the farthest island vertex. ``capsule`` uses the longest
box axis. Its radius is the enclosing circle of the other two extents, and it
falls back to the bounding sphere when that circle is longer than the axis.
"""

from __future__ import annotations

import ctypes
import json
import math
import os
from typing import Any

import blinder
import bmesh
from mathutils import Matrix, Vector

from . import api

COLLISION_KINDS = ("hull", "box", "sphere", "capsule", "coacd")
_COACD_SPEC = "blinder_collision_spec"
_PROP = "blinder_collision"
_PHYSICS_PROP = "blinder_physics"
_DENSITY = 1.0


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


def _capsule_bmesh(low: Vector, high: Vector) -> tuple[bmesh.types.BMesh, float, str, int, float]:
    extent = high - low
    axis = max(range(3), key=lambda index: float(extent[index]))
    others = [index for index in range(3) if index != axis]
    cross = 0.5 * math.hypot(float(extent[others[0]]), float(extent[others[1]]))
    length = float(extent[axis])
    center = (low + high) * 0.5
    if length <= 2.0 * cross + 1e-8:
        diagonal = 0.5 * extent.length
        return _sphere_bmesh(center, diagonal), diagonal, "sphere", -1, 0.0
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
    return bm, radius, "capsule", axis, max(length - 2.0 * radius, 1e-6)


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


def _physics_record(
    kind: str,
    shape: str,
    low: Vector,
    high: Vector,
    radius: float,
    axis: int,
    height: float,
    hull_volume: float,
) -> dict[str, Any]:
    """Mass and diagonal inertia at density 1 kg/m^3. A hull uses its mesh volume, or the box if that volume is flat."""
    extent = high - low
    size = [max(float(extent[i]), 0.0) for i in range(3)]
    sx, sy, sz = (max(component, 1e-8) for component in size)
    if shape == "box":
        volume = sx * sy * sz
    elif shape == "sphere":
        volume = (4.0 / 3.0) * math.pi * float(radius) ** 3
    elif shape == "capsule":
        volume = math.pi * float(radius) ** 2 * float(height) + (4.0 / 3.0) * math.pi * float(radius) ** 3
    else:
        volume = hull_volume if hull_volume > 1e-8 else sx * sy * sz
    mass = _DENSITY * volume
    if shape == "sphere":
        moment = 0.4 * mass * float(radius) ** 2
        inertia = [moment, moment, moment]
    elif shape == "capsule":
        radius_f = float(radius)
        height_f = float(height)
        m_cyl = _DENSITY * math.pi * radius_f ** 2 * height_f
        m_cap = mass - m_cyl
        along = 0.5 * m_cyl * radius_f ** 2 + 0.4 * m_cap * radius_f ** 2
        offset = 0.5 * height_f + 0.375 * radius_f
        perp = m_cyl * (3.0 * radius_f ** 2 + height_f ** 2) / 12.0 + m_cap * (0.4 * radius_f ** 2 + offset ** 2)
        inertia = [perp, perp, perp]
        if axis in (0, 1, 2):
            inertia[axis] = along
    else:
        inertia = [
            mass * (sy * sy + sz * sz) / 12.0,
            mass * (sx * sx + sz * sz) / 12.0,
            mass * (sx * sx + sy * sy) / 12.0,
        ]
    return {
        "kind": kind,
        "shape": shape,
        "mass": round(mass, 6),
        "inertia": [round(component, 6) for component in inertia],
        "size": [round(component, 6) for component in size],
        "radius": round(float(radius), 6),
        "height": round(float(height), 6),
        "axis": axis,
        "density": _DENSITY,
    }


def _proxy_for_island(
    source: blinder.types.Object,
    coords: list[Vector],
    kind: str,
    name: str,
) -> dict[str, Any]:
    low, high = _bounds(coords)
    center = (low + high) * 0.5
    radius = 0.0
    shape = kind
    axis = -1
    height = 0.0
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
        bm, radius, shape, axis, height = _capsule_bmesh(low, high)
    else:
        bm = None
        raise ValueError(f"kind must be one of {list(COLLISION_KINDS)}, got {kind!r}")
    try:
        hull_volume = abs(float(bm.calc_volume(signed=True))) if kind == "hull" else 0.0
        obj = _new_object(source, name, bm, kind)
    finally:
        bm.free()
    physics = _physics_record(kind, shape, low, high, radius, axis, height, hull_volume)
    obj[_PHYSICS_PROP] = json.dumps(physics)
    return {
        "name": obj.name,
        "kind": kind,
        "shape": shape,
        "vertices": len(obj.data.vertices),
        "faces": len(obj.data.polygons),
        "hide_render": bool(obj.hide_render),
        "radius": round(radius, 6),
        "height": round(height, 6),
        "mass": physics["mass"],
        "inertia": physics["inertia"],
        "bounds_min": [round(v, 6) for v in low],
        "bounds_max": [round(v, 6) for v in high],
    }


class _CoacdMesh(ctypes.Structure):
    _fields_ = (
        ("vertices_ptr", ctypes.POINTER(ctypes.c_double)),
        ("vertices_count", ctypes.c_uint64),
        ("triangles_ptr", ctypes.POINTER(ctypes.c_int)),
        ("triangles_count", ctypes.c_uint64),
    )


class _CoacdArray(ctypes.Structure):
    _fields_ = (
        ("meshes_ptr", ctypes.POINTER(_CoacdMesh)),
        ("meshes_count", ctypes.c_uint64),
    )


def _coacd_library() -> ctypes.CDLL:
    binary = os.path.dirname(os.path.abspath(blinder.app.binary_path))
    names = ("libcoacd.so", "libcoacd.dylib")
    candidates = [os.path.join(binary, "lib", name) for name in names]
    candidates.extend(os.path.join(binary, name) for name in names)
    for path in candidates:
        if os.path.isfile(path):
            lib = ctypes.CDLL(path)
            lib.CoACD_run.argtypes = [
                ctypes.POINTER(_CoacdMesh),
                ctypes.c_double,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_bool,
                ctypes.c_bool,
                ctypes.c_bool,
                ctypes.c_int,
                ctypes.c_bool,
                ctypes.c_double,
                ctypes.c_int,
                ctypes.c_uint,
                ctypes.c_bool,
            ]
            lib.CoACD_run.restype = _CoacdArray
            lib.CoACD_freeMeshArray.argtypes = [_CoacdArray]
            lib.CoACD_lastError.restype = ctypes.c_char_p
            return lib
    raise RuntimeError(
        "CoACD is not in this build (libcoacd was not found next to the binary). "
        "Rebuild the full agent preset with WITH_COACD."
    )


def _orient_triangles(triangles: list[list[int]]) -> list[list[int]]:
    """Give adjacent triangles opposite directions so each directed edge is unique."""
    neighbors: dict[tuple[int, int], list[int]] = {}
    for index, (a, b, c) in enumerate(triangles):
        for u, v in ((a, b), (b, c), (c, a)):
            neighbors.setdefault(tuple(sorted((u, v))), []).append(index)
    oriented = [list(face) for face in triangles]
    seen = [False] * len(oriented)
    for start in range(len(oriented)):
        if seen[start]:
            continue
        seen[start] = True
        stack = [start]
        while stack:
            face = stack.pop()
            a, b, c = oriented[face]
            for u, v in ((a, b), (b, c), (c, a)):
                for other in neighbors[tuple(sorted((u, v)))]:
                    if other == face or seen[other]:
                        continue
                    oa, ob, oc = oriented[other]
                    if (u, v) in {(oa, ob), (ob, oc), (oc, oa)}:
                        oriented[other] = [oa, oc, ob]
                    seen[other] = True
                    stack.append(other)
    return oriented


def _coacd_parts(mesh: blinder.types.Mesh, *, max_hulls: int, threshold: float, seed: int) -> list[tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]]:
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        bm.verts.ensure_lookup_table()
        if len(bm.faces) == 0:
            raise ValueError("the mesh has no triangles")
        flat_verts = [float(coord) for vert in bm.verts for coord in vert.co]
        triangles = [[int(vert.index) for vert in face.verts] for face in bm.faces]
    finally:
        bm.free()
    triangles = _orient_triangles(triangles)
    flat_tris = [index for face in triangles for index in face]
    if len(flat_tris) % 3 != 0:
        raise ValueError("the mesh did not triangulate")
    vert_buf = (ctypes.c_double * len(flat_verts))(*flat_verts)
    tri_buf = (ctypes.c_int * len(flat_tris))(*flat_tris)
    source = _CoacdMesh(vert_buf, len(flat_verts) // 3, tri_buf, len(flat_tris) // 3)
    lib = _coacd_library()
    # preprocess off: OpenVDB manifold preprocess is not linked. Search settings
    # stay below the paper defaults so a prop finishes inside a CI job.
    array = lib.CoACD_run(
        ctypes.byref(source),
        float(threshold),
        int(max_hulls),
        2,
        50,
        1000,
        10,
        60,
        2,
        False,
        True,
        False,
        256,
        False,
        0.01,
        0,
        int(seed),
        False,
    )
    try:
        if array.meshes_count == 0:
            raw = lib.CoACD_lastError()
            message = raw.decode() if raw else "CoACD returned no hulls"
            raise RuntimeError(message)
        parts: list[tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]] = []
        for index in range(int(array.meshes_count)):
            part = array.meshes_ptr[index]
            coords = [
                (
                    float(part.vertices_ptr[3 * vertex]),
                    float(part.vertices_ptr[3 * vertex + 1]),
                    float(part.vertices_ptr[3 * vertex + 2]),
                )
                for vertex in range(int(part.vertices_count))
            ]
            faces = [
                (
                    int(part.triangles_ptr[3 * face]),
                    int(part.triangles_ptr[3 * face + 1]),
                    int(part.triangles_ptr[3 * face + 2]),
                )
                for face in range(int(part.triangles_count))
            ]
            parts.append((coords, faces))
        return parts
    finally:
        if array.meshes_ptr:
            lib.CoACD_freeMeshArray(array)


def _mesh_from_parts(coords: list[tuple[float, float, float]], faces: list[tuple[int, int, int]]) -> bmesh.types.BMesh:
    bm = bmesh.new()
    verts = [bm.verts.new(co) for co in coords]
    bm.verts.ensure_lookup_table()
    for a, b, c in faces:
        try:
            bm.faces.new((verts[a], verts[b], verts[c]))
        except ValueError:
            continue
    return bm


def _coacd_proxies(
    source: blinder.types.Object,
    mesh: blinder.types.Mesh,
    *,
    max_hulls: int,
    threshold: float,
    seed: int,
) -> list[dict[str, Any]]:
    try:
        parts = _coacd_parts(mesh, max_hulls=max_hulls, threshold=threshold, seed=seed)
    except RuntimeError as exc:
        raise RuntimeError(f"CoACD on {source.name!r} failed: {exc}") from exc
    created: list[dict[str, Any]] = []
    for index, (coords, faces) in enumerate(parts):
        bm = _mesh_from_parts(coords, faces)
        try:
            volume = abs(float(bm.calc_volume(signed=True)))
            obj = _new_object(source, f"{source.name}_coacd_{index}", bm, "coacd")
        finally:
            bm.free()
        vectors = [Vector(co) for co in coords]
        low, high = _bounds(vectors)
        physics = _physics_record("coacd", "hull", low, high, 0.0, -1, 0.0, volume)
        obj[_PHYSICS_PROP] = json.dumps(physics)
        created.append(
            {
                "name": obj.name,
                "kind": "coacd",
                "shape": "hull",
                "vertices": len(obj.data.vertices),
                "faces": len(obj.data.polygons),
                "hide_render": bool(obj.hide_render),
                "radius": 0.0,
                "height": 0.0,
                "mass": physics["mass"],
                "inertia": physics["inertia"],
                "bounds_min": [round(v, 6) for v in low],
                "bounds_max": [round(v, 6) for v in high],
            }
        )
    return created


def validate_collision_spec(spec: Any, *, object_name: str = "object") -> dict[str, Any]:
    """Validate a Scene IR ``collision`` block. ``hulls`` is the CoACD part cap."""
    if not isinstance(spec, dict):
        raise TypeError(f"Object {object_name!r} collision spec must be a dict")
    unknown = set(spec.keys()) - {"hulls", "threshold", "seed"}
    if unknown:
        raise ValueError(
            f"Object {object_name!r} collision has unknown keys {sorted(unknown)}; "
            "expected any of 'hulls', 'threshold', 'seed'"
        )
    if "hulls" not in spec:
        raise ValueError(f"Object {object_name!r} collision.hulls is required")
    hulls = spec["hulls"]
    if isinstance(hulls, bool) or not isinstance(hulls, int) or hulls < 1:
        raise ValueError(f"Object {object_name!r} collision.hulls must be an integer >= 1, got {hulls!r}")
    out: dict[str, Any] = {"hulls": hulls}
    if "threshold" in spec:
        threshold = spec["threshold"]
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not 0 < float(threshold) <= 1:
            raise ValueError(f"Object {object_name!r} collision.threshold must be a number in (0, 1]")
        out["threshold"] = float(threshold)
    if "seed" in spec:
        seed = spec["seed"]
        if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
            raise ValueError(f"Object {object_name!r} collision.seed must be an integer >= 0")
        out["seed"] = seed
    return out


def bind_collision_compound(
    target: str,
    *,
    proxies: list[str] | None = None,
    release_frame: int | None = None,
) -> dict[str, Any]:
    """Parent collision proxies to the visible object as one compound body.

    The body stays kinematic, so it follows a parent or an animated path.
    ``release_frame`` is stored for the rigid-body bake, which switches the
    body to simulated on that frame. Blender keeps the linear and angular
    velocity of a kinematic body when that switch happens.
    """
    if not blinder.app.build_options.bullet:
        raise RuntimeError("This build does not include Bullet (WITH_BULLET is off)")
    obj = api.get_object(target)
    api._require_mesh(obj)
    if release_frame is not None and (isinstance(release_frame, bool) or not isinstance(release_frame, int)):
        raise ValueError("'release_frame' must be an integer")
    if proxies is None:
        children = [
            child.name for child in blinder.data.objects
            if child.get("blinder_collision") and (
                child.parent == obj or child.name.startswith(obj.name + "_")
            )
        ]
    else:
        if not isinstance(proxies, list) or not proxies or not all(isinstance(item, str) and item for item in proxies):
            raise ValueError("'proxies' must be a non-empty list of mesh names")
        children = list(proxies)
    if not children:
        raise ValueError(f"{obj.name!r} has no collision proxies to bind")
    bound = []
    for name in children:
        proxy = api.get_object(name)
        api._require_mesh(proxy)
        world = proxy.matrix_world.copy()
        proxy.parent = obj
        proxy.matrix_world = world
        bound.append(proxy.name)
    scene = blinder.context.scene
    if scene.rigidbody_world is None:
        blinder.ops.rigidbody.world_add()
    _activate_object(obj)
    if obj.rigid_body is None:
        blinder.ops.rigidbody.object_add(type="ACTIVE")
    obj.rigid_body.type = "ACTIVE"
    obj.rigid_body.collision_shape = "COMPOUND"
    obj.rigid_body.kinematic = True
    for name in bound:
        proxy = blinder.data.objects[name]
        _activate_object(proxy)
        if proxy.rigid_body is None:
            blinder.ops.rigidbody.object_add(type="ACTIVE")
        kind = proxy.get("blinder_collision")
        proxy.rigid_body.collision_shape = "BOX" if kind == "box" else "CONVEX_HULL"
        if proxy.rigid_body.collision_shape == "CONVEX_HULL":
            proxy.rigid_body.use_margin = True
            proxy.rigid_body.collision_margin = 0.002
    if release_frame is not None:
        obj["blinder_release_frame"] = int(release_frame)
    return {
        "source": obj.name,
        "proxies": bound,
        "shape": "COMPOUND",
        "kinematic": True,
        "release_frame": release_frame,
        "parent": obj.parent.name if obj.parent else None,
    }


def _activate_object(obj: blinder.types.Object) -> None:
    view_layer = blinder.context.view_layer
    for other in list(view_layer.objects):
        if other.select_get():
            other.select_set(False)
    obj.select_set(True)
    view_layer.objects.active = obj


def make_collision_proxies(
    target: str,
    kinds: list[str] | tuple[str, ...] | None = None,
    *,
    max_hulls: int = 16,
    threshold: float = 0.05,
    seed: int = 1,
    bind: bool = False,
    release_frame: int | None = None,
) -> dict[str, Any]:
    """Create proxy meshes for one object. Kinds default to hull, box, sphere, and capsule."""
    requested = list(("hull", "box", "sphere", "capsule") if not kinds else kinds)
    if not requested:
        raise ValueError("kinds must not be empty")
    unknown = [kind for kind in requested if kind not in COLLISION_KINDS]
    if unknown:
        raise ValueError(f"kinds must be chosen from {list(COLLISION_KINDS)}, got {unknown!r}")
    if isinstance(max_hulls, bool) or not isinstance(max_hulls, int) or max_hulls < 1:
        raise ValueError("'max_hulls' must be an integer >= 1")
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not 0 < float(threshold) <= 1:
        raise ValueError("'threshold' must be a number in (0, 1]")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("'seed' must be an integer >= 0")
    if not isinstance(bind, bool):
        raise ValueError("'bind' must be a boolean")
    obj = api.get_object(target)
    mesh = api._require_mesh(obj)
    if len(mesh.polygons) == 0:
        raise ValueError(f"{obj.name!r} has no faces")
    created: list[dict[str, Any]] = []
    islands = _islands(mesh)
    if "coacd" in requested:
        created.extend(
            _coacd_proxies(obj, mesh, max_hulls=max_hulls, threshold=float(threshold), seed=seed)
        )
        obj[_COACD_SPEC] = json.dumps({"hulls": max_hulls, "threshold": float(threshold), "seed": seed})
    for kind in requested:
        if kind == "coacd":
            continue
        for index, vert_ids in enumerate(islands):
            suffix = f"_{index}" if len(islands) > 1 else ""
            name = f"{obj.name}_{kind}{suffix}"
            coords = [mesh.vertices[vid].co.copy() for vid in vert_ids]
            created.append(_proxy_for_island(obj, coords, kind, name))
    result = {
        "source": obj.name,
        "islands": len(islands),
        "proxies": created,
        "note": (
            "Proxies are meshes. Export writes KHR_implicit_shapes and "
            "KHR_physics_rigid_bodies for glTF, and UsdPhysics collision, rigid-body, "
            "and mass schemas for USD, without importing pxr.UsdPhysics."
        ),
    }
    if bind:
        names = [item["name"] for item in created if isinstance(item, dict) and "name" in item]
        result["compound"] = bind_collision_compound(obj.name, proxies=names, release_frame=release_frame)
    return result
