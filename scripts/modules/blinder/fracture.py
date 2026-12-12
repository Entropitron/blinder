# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Voronoi fracture into separate meshes.

Seeds are placed in the mesh bounding box. Each piece is the source mesh
clipped by the perpendicular bisector of that seed and every other seed.
The clip is ``bmesh.ops.bisect_plane``. Bullet is not involved. The source
object stays; each piece is a new mesh in the same collection with the
source world matrix.
"""

from __future__ import annotations

import random
from typing import Any

import blinder
import bmesh
from mathutils import Vector

from . import api

_PROP = "blinder_fracture"


def fracture_mesh(
    name: str,
    *,
    count: int = 6,
    seed: int = 0,
) -> dict[str, Any]:
    """Split one mesh into ``count`` Voronoi pieces. The same seed repeats the cuts."""
    if isinstance(count, bool) or not isinstance(count, int) or not 2 <= count <= 64:
        raise ValueError("'count' must be an integer from 2 to 64")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("'seed' must be an integer >= 0")
    source = api.get_object(name)
    mesh = api._require_mesh(source)
    if len(mesh.polygons) == 0:
        raise ValueError(f"{source.name!r} has no faces")
    coords = [vert.co.copy() for vert in mesh.vertices]
    low = Vector((min(co.x for co in coords), min(co.y for co in coords), min(co.z for co in coords)))
    high = Vector((max(co.x for co in coords), max(co.y for co in coords), max(co.z for co in coords)))
    rng = random.Random(seed)
    seeds = [
        Vector((rng.uniform(low.x, high.x), rng.uniform(low.y, high.y), rng.uniform(low.z, high.z)))
        for _ in range(count)
    ]
    base = bmesh.new()
    try:
        base.from_mesh(mesh)
        pieces: list[dict[str, Any]] = []
        for index, own in enumerate(seeds):
            piece = _clip_cell(base, seeds, index, own)
            try:
                if len(piece.faces) == 0:
                    continue
                obj = _new_piece(source, f"{source.name}_fracture_{index}", piece)
            finally:
                piece.free()
            pieces.append(
                {
                    "name": obj.name,
                    "vertices": len(obj.data.vertices),
                    "faces": len(obj.data.polygons),
                    "seed": [round(float(v), 6) for v in own],
                }
            )
    finally:
        base.free()
    if len(pieces) < 2:
        raise RuntimeError(f"Voronoi fracture of {source.name!r} produced {len(pieces)} piece(s)")
    return {
        "source": source.name,
        "count": count,
        "seed": seed,
        "pieces": pieces,
    }


def _clip_cell(base: bmesh.types.BMesh, seeds: list[Vector], index: int, own: Vector) -> bmesh.types.BMesh:
    piece = base.copy()
    for other_index, other in enumerate(seeds):
        if other_index == index:
            continue
        delta = own - other
        if delta.length <= 1e-8:
            continue
        geom = list(piece.verts) + list(piece.edges) + list(piece.faces)
        if not geom:
            break
        # The normal points toward this seed, so the kept side is outside the plane.
        bmesh.ops.bisect_plane(
            piece,
            geom=geom,
            dist=1e-6,
            plane_co=(own + other) * 0.5,
            plane_no=delta.normalized(),
            clear_inner=True,
            clear_outer=False,
        )
    return piece


def _new_piece(source: blinder.types.Object, name: str, bm: bmesh.types.BMesh) -> blinder.types.Object:
    mesh = blinder.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(mesh)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    obj.matrix_world = source.matrix_world.copy()
    collection = source.users_collection[0] if source.users_collection else blinder.context.scene.collection
    collection.objects.link(obj)
    obj[_PROP] = source.name
    return obj
