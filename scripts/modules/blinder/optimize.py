# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Stateless mesh cleanup, decimation, voxel remesh, and USD LOD chains.

Every operation addresses a mesh by name or object handle. Selection, active
object, and mode are left unchanged: edits go through `bmesh` or through
`blinder.api` helpers that scope `blinder.ops` and restore caller state.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
from typing import Any, Sequence

import bmesh
import blinder
from mathutils import Vector

from . import api

ObjectRef = api.ObjectRef

CLEANUP_KEYS = frozenset(
    {
        "merge_distance",
        "remove_loose",
        "dissolve_degenerate",
        "recalc_normals",
        "triangulate",
        "guard_topology",
    }
)
DECIMATE_KEYS = frozenset({"target_triangles", "ratio", "mode", "preserve_uvs", "triangulate"})
REMESH_KEYS = frozenset({"voxel_size", "adaptivity", "smooth_normals", "project_uvs"})
_DECIMATE_MODES = frozenset({"COLLAPSE", "UNSUBDIVIDE", "DISSOLVE"})
_MIN_COLLAPSE_RATIO = 0.01


def _counts_from_bmesh(bm: bmesh.types.BMesh) -> dict[str, int]:
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    triangles = 0
    for face in bm.faces:
        triangles += max(len(face.verts) - 2, 0)
    return {
        "vertices": len(bm.verts),
        "edges": len(bm.edges),
        "faces": len(bm.faces),
        "triangles": triangles,
    }


def _topology_from_bmesh(bm: bmesh.types.BMesh) -> dict[str, Any]:
    """Edge classes and watertightness, using the same rules as mesh inspection.

    A wire edge has no faces, a boundary edge has one, and a non-manifold edge
    has any other count that is not exactly two. `is_watertight` also rejects
    non-manifold vertices, non-contiguous windings, and loose vertices.
    """
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    wire_edges = 0
    boundary_edges = 0
    non_manifold_edges = 0
    non_contiguous_edges = 0
    loose_verts = 0
    non_manifold_verts = 0
    for edge in bm.edges:
        n_faces = len(edge.link_faces)
        if n_faces == 0:
            wire_edges += 1
        elif n_faces == 1:
            boundary_edges += 1
        elif not edge.is_manifold:
            non_manifold_edges += 1
        elif not edge.is_contiguous:
            non_contiguous_edges += 1
    for vert in bm.verts:
        if not vert.link_edges:
            loose_verts += 1
        elif not vert.is_manifold:
            non_manifold_verts += 1
    face_count = len(bm.faces)
    is_manifold = (
        face_count > 0
        and non_manifold_edges == 0
        and non_manifold_verts == 0
        and non_contiguous_edges == 0
    )
    is_watertight = (
        face_count > 0
        and is_manifold
        and boundary_edges == 0
        and wire_edges == 0
        and loose_verts == 0
    )
    return {
        "non_manifold_edges": non_manifold_edges,
        "boundary_edges": boundary_edges,
        "wire_edges": wire_edges,
        "is_watertight": is_watertight,
    }


def _cleanup_snapshot(bm: bmesh.types.BMesh) -> dict[str, Any]:
    counts = _counts_from_bmesh(bm)
    counts.update(_topology_from_bmesh(bm))
    return counts


def _topology_delta(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    delta = {
        "non_manifold_edges": int(after["non_manifold_edges"]) - int(before["non_manifold_edges"]),
        "boundary_edges": int(after["boundary_edges"]) - int(before["boundary_edges"]),
        "wire_edges": int(after["wire_edges"]) - int(before["wire_edges"]),
    }
    delta["regressed"] = bool(
        delta["non_manifold_edges"] > 0
        or delta["boundary_edges"] > 0
        or delta["wire_edges"] > 0
        or (bool(before["is_watertight"]) and not bool(after["is_watertight"]))
    )
    return delta


def mesh_stage_counts(obj: blinder.types.Object) -> dict[str, Any]:
    """Vertex and triangle counts plus edge topology for one mesh."""
    mesh = api._require_mesh(obj)
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        counts = _cleanup_snapshot(bm)
    finally:
        bm.free()
    counts["name"] = obj.name
    return counts


def _counts_from_mesh(mesh: blinder.types.Mesh) -> dict[str, int]:
    mesh.update()
    mesh.calc_loop_triangles()
    return {
        "vertices": len(mesh.vertices),
        "edges": len(mesh.edges),
        "faces": len(mesh.polygons),
        "triangles": len(mesh.loop_triangles),
    }


def _ensure_single_user_mesh(obj: blinder.types.Object) -> blinder.types.Mesh:
    mesh = api._require_mesh(obj)
    if mesh.users > 1:
        obj.data = mesh.copy()
        mesh = obj.data
    return mesh


def _triangle_count(obj: blinder.types.Object) -> int:
    return _counts_from_mesh(api._require_mesh(obj))["triangles"]


def _has_uvs(obj: blinder.types.Object) -> bool:
    mesh = api._require_mesh(obj)
    return bool(mesh.uv_layers)


def _clamp_collapse_ratio(ratio: float) -> float:
    if ratio > 1.0:
        return 1.0
    if ratio < _MIN_COLLAPSE_RATIO:
        return _MIN_COLLAPSE_RATIO
    return float(ratio)


def _validate_explicit_ratio(ratio: float) -> float:
    value = float(ratio)
    if not (value > 0.0 and value <= 1.0):
        raise ValueError(f"ratio must be in (0.0, 1.0], got {ratio!r}")
    return value


def _resolve_collapse_ratio(
    obj: blinder.types.Object,
    *,
    target_triangles: int | None,
    ratio: float | None,
) -> tuple[float, int, int | None]:
    if (target_triangles is None) == (ratio is None):
        raise ValueError("Provide exactly one of target_triangles or ratio")
    before = _triangle_count(obj)
    if before <= 0:
        raise ValueError(f"Mesh {obj.name!r} has no triangles to decimate")
    if target_triangles is not None:
        budget = int(target_triangles)
        if budget <= 0:
            raise ValueError(f"target_triangles must be > 0, got {target_triangles!r}")
        applied = _clamp_collapse_ratio(budget / float(before))
        return applied, before, budget
    assert ratio is not None
    applied = _validate_explicit_ratio(ratio)
    return applied, before, None


def _apply_decimate_modifier(
    obj: blinder.types.Object,
    *,
    mode: str,
    ratio: float,
    triangulate: bool,
    vertex_group: str | None = None,
    vertex_group_factor: float | None = None,
) -> None:
    decimate_mode = str(mode).upper()
    if decimate_mode not in _DECIMATE_MODES:
        raise ValueError(f"mode must be one of {sorted(_DECIMATE_MODES)}, got {mode!r}")
    props: dict[str, Any] = {"decimate_type": decimate_mode}
    if decimate_mode == "COLLAPSE":
        props["ratio"] = float(ratio)
        props["use_collapse_triangulate"] = bool(triangulate)
        # Weight 0 (or a missing group entry) is never collapsed. Weight 1 collapses
        # at the normal quadric cost. The caller removes the group after this returns.
        if vertex_group:
            props["vertex_group"] = str(vertex_group)
            props["vertex_group_factor"] = 1.0 if vertex_group_factor is None else float(vertex_group_factor)
    elif decimate_mode == "UNSUBDIVIDE":
        props["iterations"] = 2
    else:
        props["angle_limit"] = 0.087266  # 5 degrees; planar dissolve
    mod = api.add_modifier(obj, "DECIMATE", name="BlinderDecimate", **props)
    mod_name = mod.name
    try:
        api.apply_modifier(obj, mod_name)
    finally:
        current = blinder.data.objects.get(obj.name)
        if current is not None and mod_name in current.modifiers:
            current.modifiers.remove(current.modifiers[mod_name])


def _apply_remesh_modifier(obj: blinder.types.Object, *, voxel_size: float, adaptivity: float, smooth: bool) -> None:
    mod = api.add_modifier(
        obj,
        "REMESH",
        name="BlinderRemesh",
        mode="VOXEL",
        voxel_size=float(voxel_size),
        adaptivity=float(adaptivity),
        use_smooth_shade=bool(smooth),
    )
    mod_name = mod.name
    try:
        api.apply_modifier(obj, mod_name)
    finally:
        current = blinder.data.objects.get(obj.name)
        if current is not None and mod_name in current.modifiers:
            current.modifiers.remove(current.modifiers[mod_name])


def _copy_target(
    target: ObjectRef,
    copy_name: str | None,
    collection: api.CollectionRef | None = None,
) -> tuple[blinder.types.Object, blinder.types.Object]:
    source = api.get_object(target)
    api._require_mesh(source)
    if copy_name is None:
        _ensure_single_user_mesh(source)
        return source, source
    if not isinstance(copy_name, str) or not copy_name.strip():
        raise ValueError("copy_name must be a non-empty string")
    if copy_name in blinder.data.objects:
        raise ValueError(f"Object {copy_name!r} already exists")
    duplicate = api.duplicate(source, name=copy_name, linked=False, collection=collection)
    _ensure_single_user_mesh(duplicate)
    return source, duplicate


def validate_optimize_spec(spec: Any, *, object_name: str = "object") -> dict[str, Any]:
    """Validate a Scene IR `optimize` block without touching the scene."""
    if not isinstance(spec, dict):
        raise TypeError(f"Object {object_name!r} optimize spec must be a dict")
    unknown = set(spec.keys()) - {"cleanup", "decimate", "remesh"}
    if unknown:
        raise ValueError(
            f"Object {object_name!r} optimize has unknown keys {sorted(unknown)}; "
            "expected any of 'cleanup', 'decimate', 'remesh'"
        )
    sections = {
        "cleanup": CLEANUP_KEYS,
        "decimate": DECIMATE_KEYS,
        "remesh": REMESH_KEYS,
    }
    for section, allowed in sections.items():
        if section not in spec or spec[section] is None:
            continue
        block = spec[section]
        if not isinstance(block, dict):
            raise TypeError(f"Object {object_name!r} optimize.{section} must be a dict")
        bad = set(block.keys()) - allowed
        if bad:
            raise ValueError(
                f"Object {object_name!r} optimize.{section} has unknown keys {sorted(bad)}; "
                f"expected any of {sorted(allowed)}"
            )
    return spec


def cleanup_mesh(
    target: ObjectRef,
    *,
    merge_distance: float = 0.0001,
    remove_loose: bool = True,
    dissolve_degenerate: bool = True,
    recalc_normals: bool = True,
    triangulate: bool = False,
    guard_topology: bool = False,
) -> dict[str, Any]:
    """Weld, delete loose geometry, dissolve degenerates, and optionally triangulate via `bmesh`.

    `before` and `after` keep the vertex, edge, face, and triangle counts and also
    report `non_manifold_edges`, `boundary_edges`, `wire_edges`, and `is_watertight`.
    `topology_delta` is the change in those edge counts plus `regressed`. With
    `guard_topology`, a cleanup that adds non-manifold, boundary, or wire edges,
    or that opens a watertight mesh, is discarded: the mesh data is left as it
    was, `reverted` is true, `after` matches `before`, and `attempted_after` is
    the snapshot that was rejected. `topology_delta` still describes that attempt.

    The call does not change selection, the active object, or object mode.
    """
    if not isinstance(guard_topology, bool):
        raise TypeError(f"guard_topology must be a boolean, got {guard_topology!r}")
    obj = api.get_object(target)
    mesh = _ensure_single_user_mesh(obj)
    distance = float(merge_distance)
    if distance < 0.0:
        raise ValueError(f"merge_distance must be >= 0, got {merge_distance!r}")

    bm = bmesh.new()
    reverted = False
    attempted_after: dict[str, Any] | None = None
    try:
        bm.from_mesh(mesh)
        before = _cleanup_snapshot(bm)
        if distance > 0.0 and bm.verts:
            bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=distance)
        if remove_loose:
            loose_verts = [vert for vert in bm.verts if not vert.link_edges]
            if loose_verts:
                bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")
            loose_edges = [edge for edge in bm.edges if not edge.link_faces]
            if loose_edges:
                bmesh.ops.delete(bm, geom=loose_edges, context="EDGES")
        if dissolve_degenerate and bm.edges:
            bmesh.ops.dissolve_degenerate(bm, edges=list(bm.edges), dist=distance if distance > 0.0 else 1e-6)
        if recalc_normals and bm.faces:
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        if triangulate and bm.faces:
            bmesh.ops.triangulate(bm, faces=list(bm.faces), quad_method="BEAUTY", ngon_method="BEAUTY")
        attempted_after = _cleanup_snapshot(bm)
        delta = _topology_delta(before, attempted_after)
        reverted = bool(guard_topology and delta["regressed"])
        if reverted:
            after = dict(before)
        else:
            bm.to_mesh(mesh)
            after = attempted_after
    finally:
        bm.free()
    if not reverted:
        mesh.update()
    result: dict[str, Any] = {
        "object": obj,
        "before": before,
        "after": after,
        "topology_delta": delta,
        "reverted": reverted,
    }
    if reverted:
        result["attempted_after"] = attempted_after
    return result


def _face_components(bm: bmesh.types.BMesh) -> list[list[bmesh.types.BMFace]]:
    pending = set(bm.faces)
    components: list[list[bmesh.types.BMFace]] = []
    while pending:
        seed = pending.pop()
        stack = [seed]
        group = [seed]
        while stack:
            face = stack.pop()
            for edge in face.edges:
                for other in edge.link_faces:
                    if other in pending:
                        pending.remove(other)
                        stack.append(other)
                        group.append(other)
        components.append(group)
    return components


def repair_mesh(
    target: ObjectRef,
    *,
    fill_holes: bool = True,
    hole_sides: int = 0,
    min_island_area: float | None = None,
    min_island_faces: int | None = None,
    fix_flipped: bool = True,
    dissolve_degenerate: bool = True,
    degenerate_distance: float = 1e-6,
) -> dict[str, Any]:
    """Fill holes, drop small shells, fix flipped normals and UV islands, dissolve degenerates.

    `holes_fill` uses `sides=0` to fill every boundary. A positive `hole_sides` keeps
    only new faces with at most that many edges. Small islands are connected face
    shells below `min_island_area` or `min_island_faces`. The largest shell is kept.
    Normals go through `recalc_face_normals`. UV islands with negative signed area are mirrored.
    """
    from .uv_islands import flip_negative_islands

    obj = api.get_object(target)
    mesh = _ensure_single_user_mesh(obj)
    sides = int(hole_sides)
    if sides < 0:
        raise ValueError(f"hole_sides must be >= 0, got {hole_sides!r}")
    if min_island_area is not None and float(min_island_area) < 0.0:
        raise ValueError(f"min_island_area must be >= 0, got {min_island_area!r}")
    if min_island_faces is not None and int(min_island_faces) < 1:
        raise ValueError(f"min_island_faces must be >= 1, got {min_island_faces!r}")
    dist = float(degenerate_distance)
    if dist < 0.0:
        raise ValueError(f"degenerate_distance must be >= 0, got {degenerate_distance!r}")

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        before = _counts_from_bmesh(bm)
        before_components = len(_face_components(bm)) if bm.faces else 0
        filled = 0
        removed_islands = 0
        normals_flipped = 0
        uv_flipped = 0
        if dissolve_degenerate and bm.edges:
            bmesh.ops.dissolve_degenerate(bm, edges=list(bm.edges), dist=dist if dist > 0.0 else 1e-8)
        if fill_holes:
            boundary = [edge for edge in bm.edges if len(edge.link_faces) == 1]
            if boundary:
                result = bmesh.ops.holes_fill(bm, edges=boundary, sides=sides)
                filled = len(result.get("faces", []))
        if (min_island_area is not None or min_island_faces is not None) and bm.faces:
            groups = _face_components(bm)
            if len(groups) > 1:
                scored = []
                for group in groups:
                    area = sum(float(face.calc_area()) for face in group)
                    scored.append((area, len(group), group))
                scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
                drop: list[bmesh.types.BMFace] = []
                for area, count, group in scored[1:]:
                    small_area = min_island_area is not None and area < float(min_island_area)
                    small_count = min_island_faces is not None and count < int(min_island_faces)
                    if small_area or small_count:
                        drop.extend(group)
                if drop:
                    removed_islands = len({id(face) for face in drop})
                    bmesh.ops.delete(bm, geom=drop, context="FACES")
                    removed_islands = len(drop)
        if fix_flipped and bm.faces:
            before_normals = [face.normal.copy() for face in bm.faces]
            faces = list(bm.faces)
            bmesh.ops.recalc_face_normals(bm, faces=faces)
            for face, old in zip(bm.faces, before_normals):
                if face.is_valid and face.normal.dot(old) < 0.0:
                    normals_flipped += 1
            uv_layer = bm.loops.layers.uv.active
            if uv_layer is not None:
                uv_flipped = flip_negative_islands(bm, uv_layer)
        after = _counts_from_bmesh(bm)
        after_components = len(_face_components(bm)) if bm.faces else 0
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    return {
        "object": obj,
        "before": before,
        "after": after,
        "holes_filled": filled,
        "faces_removed": removed_islands,
        "components_before": before_components,
        "components_after": after_components,
        "normals_flipped": normals_flipped,
        "uv_islands_flipped": uv_flipped,
    }


def decimate_mesh(
    target: ObjectRef,
    *,
    target_triangles: int | None = None,
    ratio: float | None = None,
    mode: str = "COLLAPSE",
    preserve_uvs: bool = True,
    triangulate: bool = False,
    copy_name: str | None = None,
) -> dict[str, Any]:
    """Decimate `target` in place, or a duplicate when `copy_name` is set.

    `target_triangles` becomes a collapse ratio from the current triangulated
    face count, clamped to [0.01, 1.0]. An explicit `ratio` must be in (0.0, 1.0].
    Existing UV layers are kept. When the mesh has no UVs and `preserve_uvs` is
    true, Smart UV Project runs after decimation. Normals are made outward.
    """
    decimate_mode = str(mode).upper()
    if decimate_mode not in _DECIMATE_MODES:
        raise ValueError(f"mode must be one of {sorted(_DECIMATE_MODES)}, got {mode!r}")
    source, obj = _copy_target(target, copy_name)
    if decimate_mode != "COLLAPSE":
        if target_triangles is None and ratio is None:
            raise ValueError("Provide ratio or target_triangles to choose a collapse amount")
        if target_triangles is not None and ratio is not None:
            raise ValueError("Provide exactly one of target_triangles or ratio")
        before = _triangle_count(obj)
        applied_ratio = 1.0
        requested_budget = int(target_triangles) if target_triangles is not None else None
        _apply_decimate_modifier(obj, mode=decimate_mode, ratio=1.0, triangulate=triangulate)
    else:
        applied_ratio, before, requested_budget = _resolve_collapse_ratio(
            obj,
            target_triangles=target_triangles,
            ratio=ratio,
        )
        if applied_ratio < 1.0 - 1e-8:
            _apply_decimate_modifier(obj, mode="COLLAPSE", ratio=applied_ratio, triangulate=triangulate)
        elif triangulate:
            api.triangulate(obj)
    api.recalc_normals(obj, inside=False)
    if preserve_uvs and not _has_uvs(obj):
        api.uv_smart_project(obj)
    after = _triangle_count(obj)
    achieved = (after / float(before)) if before else 1.0
    return {
        "object": obj,
        "source": source,
        "before_triangles": before,
        "after_triangles": after,
        "achieved_ratio": round(achieved, 6),
        "target_triangles": requested_budget,
    }


def _is_watertight(obj: blinder.types.Object) -> bool:
    mesh = api._require_mesh(obj)
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        if not bm.faces or not bm.verts:
            return False
        for vert in bm.verts:
            if not vert.is_manifold or not vert.link_edges:
                return False
        for edge in bm.edges:
            if len(edge.link_faces) != 2 or not edge.is_manifold or not edge.is_contiguous:
                return False
        return True
    finally:
        bm.free()


def remesh_voxel(
    target: ObjectRef,
    *,
    voxel_size: float = 0.05,
    adaptivity: float = 0.0,
    smooth_normals: bool = True,
    project_uvs: bool = True,
    copy_name: str | None = None,
) -> dict[str, Any]:
    """Replace `target` (or a duplicate) with a voxel remesh and report watertightness."""
    size = float(voxel_size)
    adapt = float(adaptivity)
    if size <= 0.0:
        raise ValueError(f"voxel_size must be > 0, got {voxel_size!r}")
    if adapt < 0.0 or adapt > 1.0:
        raise ValueError(f"adaptivity must be in [0, 1], got {adaptivity!r}")
    source, obj = _copy_target(target, copy_name)
    before = _counts_from_mesh(obj.data)
    _apply_remesh_modifier(obj, voxel_size=size, adaptivity=adapt, smooth=bool(smooth_normals))
    api.recalc_normals(obj, inside=False)
    if smooth_normals:
        api.shade_smooth(obj, smooth=True)
    if project_uvs:
        api.uv_smart_project(obj)
    after = _counts_from_mesh(obj.data)
    return {
        "object": obj,
        "source": source,
        "before": before,
        "after": after,
        "watertight": _is_watertight(obj),
        "voxel_size": size,
        "adaptivity": adapt,
    }


def _as_ratio_list(ratios: Sequence[float]) -> list[float]:
    if isinstance(ratios, (str, bytes)) or not isinstance(ratios, (list, tuple)) or not ratios:
        raise ValueError("ratios must be a non-empty sequence of floats in (0.0, 1.0]")
    parsed: list[float] = []
    for ratio in ratios:
        parsed.append(_validate_explicit_ratio(float(ratio)))
    return parsed


def _as_budget_list(target_triangles: Any, count: int) -> list[int] | None:
    if target_triangles is None:
        return None
    if isinstance(target_triangles, bool):
        raise TypeError("target_triangles must be an int or a list of ints")
    if isinstance(target_triangles, int):
        if count != 1:
            raise ValueError(
                "target_triangles as a single integer requires a one-level chain; "
                "pass a list with one budget per ratio"
            )
        if target_triangles <= 0:
            raise ValueError("target_triangles must be > 0")
        return [int(target_triangles)]
    if isinstance(target_triangles, (list, tuple)):
        if len(target_triangles) != count:
            raise ValueError(
                f"target_triangles length ({len(target_triangles)}) must match ratios length ({count})"
            )
        budgets: list[int] = []
        for value in target_triangles:
            budget = int(value)
            if budget <= 0:
                raise ValueError(f"target_triangles entries must be > 0, got {value!r}")
            budgets.append(budget)
        return budgets
    raise TypeError("target_triangles must be an int or a list of ints")


def _planned_reduction(prev_ratio: float | None, ratio: float, prev_budget: int | None, budget: int | None) -> bool:
    if prev_ratio is None:
        return False
    if budget is not None and prev_budget is not None:
        return budget < prev_budget
    if ratio < prev_ratio - 1e-8:
        return True
    if budget is not None and prev_budget is None and ratio <= prev_ratio:
        return True
    return False


def _force_fewer_triangles(obj: blinder.types.Object, previous_triangles: int) -> int:
    current = _triangle_count(obj)
    for _ in range(4):
        if current < previous_triangles:
            return current
        if current <= 4:
            break
        desired = max(previous_triangles - 1, 4)
        tighter = _clamp_collapse_ratio(desired / float(current))
        if tighter >= 0.999:
            tighter = 0.5
        _apply_decimate_modifier(obj, mode="COLLAPSE", ratio=tighter, triangulate=False)
        api.recalc_normals(obj, inside=False)
        current = _triangle_count(obj)
    return current


def _bake_normal_from_high(
    low: blinder.types.Object,
    high: blinder.types.Object,
    output_dir: str,
    resolution: int,
) -> str:
    import blinder
    from . import bake

    if not _has_uvs(low):
        api.uv_smart_project(low)
    if not _has_uvs(high):
        api.uv_smart_project(high)
    extent = max((float(axis) for axis in low.dimensions), default=1.0)
    cage = max(extent * 0.03, 0.001)
    hidden: list[tuple[blinder.types.Object, bool, bool]] = []
    for other in list(blinder.data.objects):
        if other.type != "MESH" or other in (low, high):
            continue
        hidden.append((other, bool(other.hide_render), bool(other.hide_viewport)))
        other.hide_render = True
        other.hide_viewport = True
    low.hide_render = False
    low.hide_viewport = False
    high.hide_render = False
    high.hide_viewport = False
    try:
        baked = bake.bake_pbr(
            low,
            output_dir,
            maps=["normal"],
            width=int(resolution),
            height=int(resolution),
            samples=1,
            margin=2,
            source_objects=[high],
            cage_extrusion=cage,
            prefix=low.name,
        )
    finally:
        for other, hide_render, hide_viewport in hidden:
            try:
                other.hide_render = hide_render
                other.hide_viewport = hide_viewport
            except ReferenceError:
                pass
    normal = baked.get("maps", {}).get("normal")
    if not isinstance(normal, dict) or not normal.get("filepath"):
        raise RuntimeError(f"Normal bake for {low.name!r} did not produce a file")
    return str(normal["filepath"])


def _screen_coverage(level: int) -> float:
    """Screen fraction at which this LOD becomes the preferred mesh. LOD0 is 1."""
    return 1.0 / float(2 ** int(level))


def _downscale_png(path: str, size: int) -> str:
    from .textures import process_texture

    dest = f"{os.path.splitext(path)[0]}_{int(size)}.png"
    process_texture(path, dest, action="resize", width=int(size), height=int(size))
    return dest


def _file_backed_image(obj: blinder.types.Object) -> str | None:
    materials = getattr(obj.data, "materials", None) or []
    for mat in materials:
        if mat is None or not mat.use_nodes or mat.node_tree is None:
            continue
        for node in mat.node_tree.nodes:
            image = getattr(node, "image", None)
            filepath = getattr(image, "filepath", None) if image is not None else None
            if isinstance(filepath, str) and filepath.strip():
                return blinder.path.abspath(filepath)
    return None


def _bind_lod_maps(
    lod_obj: blinder.types.Object,
    normal_path: str,
    level: int,
    resolution: int,
) -> str:
    """Point this LOD at a downscaled normal (and a downscaled source color, when one exists)."""
    size = max(4, int(resolution) >> level) if level else int(resolution)
    color_path = _file_backed_image(lod_obj)
    used = normal_path
    if level > 0 and size < int(resolution):
        used = _downscale_png(normal_path, size)
        if color_path and os.path.abspath(color_path) != os.path.abspath(normal_path):
            color_path = _downscale_png(color_path, size)
    mat = api.create_pbr_material(
        f"{lod_obj.name}_Mat",
        base_color_image=color_path,
        normal_image=used,
        roughness=0.55,
    )
    api.assign_material(lod_obj, mat)
    return used


def generate_lod_chain(
    target: ObjectRef,
    *,
    ratios: Sequence[float] = (1.0, 0.5, 0.25),
    target_triangles: int | Sequence[int] | None = None,
    prefix: str | None = None,
    collection: api.CollectionRef | None = None,
    keep_source: bool = True,
    bake_normals: bool = False,
    bake_output_dir: str | None = None,
    bake_resolution: int = 512,
) -> dict[str, Any]:
    """Build LOD0..N mesh copies. A leading ratio of 1.0 copies the source unchanged.

    Later tiers decimate from fresh copies of the source to each ratio, or to a
    parallel `target_triangles` list. When `bake_normals` is set, each lower LOD
    receives a tangent-space normal map baked from LOD0.
    """
    import blinder
    source = api.get_object(target)
    api._require_mesh(source)
    ratio_list = _as_ratio_list(ratios)
    budgets = _as_budget_list(target_triangles, len(ratio_list))
    if bake_normals and (not isinstance(bake_output_dir, str) or not bake_output_dir.strip()):
        raise ValueError("bake_output_dir is required when bake_normals=True")
    resolution = int(bake_resolution)
    if resolution <= 0:
        raise ValueError(f"bake_resolution must be > 0, got {bake_resolution!r}")
    lod_prefix = prefix if isinstance(prefix, str) and prefix.strip() else source.name
    planned_names = [f"{lod_prefix}_LOD{level}" for level in range(len(ratio_list))]
    collisions = [name for name in planned_names if name in blinder.data.objects]
    if collisions:
        raise ValueError(f"LOD object names already exist: {collisions}")

    source_triangles = _triangle_count(source)
    lods: list[dict[str, Any]] = []
    lod_objects: list[blinder.types.Object] = []
    previous_triangles: int | None = None
    previous_ratio: float | None = None
    previous_budget: int | None = None
    for level, ratio in enumerate(ratio_list):
        budget = budgets[level] if budgets is not None else None
        _source_obj, lod_obj = _copy_target(source, planned_names[level], collection)
        if budget is not None or ratio < 1.0 - 1e-8:
            decimate_mesh(
                lod_obj,
                target_triangles=budget,
                ratio=None if budget is not None else ratio,
                mode="COLLAPSE",
                preserve_uvs=True,
                triangulate=False,
                copy_name=None,
            )
        if _planned_reduction(previous_ratio, ratio, previous_budget, budget) and previous_triangles is not None:
            current = _triangle_count(lod_obj)
            if current >= previous_triangles:
                current = _force_fewer_triangles(lod_obj, previous_triangles)
            if current >= previous_triangles:
                raise RuntimeError(
                    f"LOD{level} ({lod_obj.name}) has {current} triangles, "
                    f"which is not below LOD{level - 1} ({previous_triangles})"
                )
        counts = _counts_from_mesh(lod_obj.data)
        coverage = _screen_coverage(level)
        lod_obj["blinder_screen_coverage"] = coverage
        entry = {
            "level": level,
            "name": lod_obj.name,
            "ratio": ratio if budget is None else round(counts["triangles"] / float(source_triangles), 6) if source_triangles else 1.0,
            "triangles": counts["triangles"],
            "vertices": counts["vertices"],
            "screen_coverage": coverage,
        }
        lods.append(entry)
        lod_objects.append(lod_obj)
        previous_triangles = counts["triangles"]
        previous_ratio = ratio
        previous_budget = budget

    if bake_normals:
        assert bake_output_dir is not None
        os.makedirs(bake_output_dir, exist_ok=True)
        high = lod_objects[0]
        for lod_obj, entry in zip(lod_objects[1:], lods[1:]):
            baked = _bake_normal_from_high(lod_obj, high, bake_output_dir, resolution)
            entry["normal_map"] = _bind_lod_maps(lod_obj, baked, int(entry["level"]), resolution)

    if not keep_source:
        if all(lod_obj != source for lod_obj in lod_objects):
            api.delete(source)

    return {
        "source": source if keep_source else source.name,
        "lod_count": len(lods),
        "lods": lods,
    }


def _safe_stem(name: str) -> str:
    cleaned = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in str(name).strip())
    cleaned = cleaned.strip("_.") or "Asset"
    return cleaned


def _fmt_num(value: float) -> str:
    number = float(value)
    if abs(number) < 1e-8:
        return "0"
    text = f"{number:.6f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-") else "0"


def _fmt_tuple(values: Sequence[float]) -> str:
    return "(" + ", ".join(_fmt_num(v) for v in values) + ")"


def _chunked(values: Sequence[str], width: int = 8) -> str:
    if not values:
        return "[]"
    lines = []
    for start in range(0, len(values), width):
        lines.append(", ".join(values[start : start + width]))
    if len(lines) == 1:
        return "[" + lines[0] + "]"
    return "[\n            " + ",\n            ".join(lines) + "\n        ]"


def _blender_to_usd(co: Vector) -> tuple[float, float, float]:
    """Blinder Z-up, Y-forward point to USD Y-up, -Z-forward."""
    return (float(co.x), float(co.z), float(-co.y))


def _write_mesh_to_usda(obj: blinder.types.Object, filepath: str, prim_path: str) -> str:
    """Write one self-contained `#usda 1.0` mesh layer. Used when the USD exporter is off."""
    mesh = api._require_mesh(obj)
    mesh.update()
    if len(mesh.polygons) == 0 or len(mesh.vertices) == 0:
        raise ValueError(f"Cannot export empty mesh {obj.name!r} to USDA")

    parts = [part for part in str(prim_path).split("/") if part]
    if not parts:
        raise ValueError(f"prim_path must contain a prim name, got {prim_path!r}")
    root_name = parts[-1]
    normal_mat = obj.matrix_world.to_3x3().inverted_safe().transposed()
    world = obj.matrix_world

    points = []
    for vert in mesh.vertices:
        points.append(_fmt_tuple(_blender_to_usd(world @ vert.co)))

    counts: list[str] = []
    indices: list[str] = []
    normals: list[str] = []
    uvs: list[str] = []
    uv_layer = mesh.uv_layers.active
    for poly in mesh.polygons:
        counts.append(str(int(poly.loop_total)))
        normal = (normal_mat @ poly.normal).normalized()
        normal_usd = _fmt_tuple(_blender_to_usd(normal))
        for loop_index in poly.loop_indices:
            indices.append(str(int(mesh.loops[loop_index].vertex_index)))
            normals.append(normal_usd)
            if uv_layer is not None:
                uv = uv_layer.data[loop_index].uv
                uvs.append(_fmt_tuple((float(uv.x), float(uv.y))))

    lines = [
        "#usda 1.0",
        "(",
        f'    defaultPrim = "{root_name}"',
        "    metersPerUnit = 1",
        '    upAxis = "Y"',
        ")",
        "",
        f'def Xform "{root_name}"',
        "{",
        '    def Mesh "Geom"',
        "    {",
        "        uniform token orientation = \"rightHanded\"",
        "        uniform token subdivisionScheme = \"none\"",
        f"        int[] faceVertexCounts = {_chunked(counts)}",
        f"        int[] faceVertexIndices = {_chunked(indices)}",
        f"        point3f[] points = {_chunked(points, 4)}",
        f"        normal3f[] normals = {_chunked(normals, 4)} (",
        '            interpolation = "faceVarying"',
        "        )",
    ]
    if uvs:
        lines.extend(
            [
                f"        texCoord2f[] primvars:st = {_chunked(uvs, 4)} (",
                '            interpolation = "faceVarying"',
                "        )",
            ]
        )
    lines.extend(["    }", "}", ""])
    abs_path = os.path.abspath(filepath)
    os.makedirs(os.path.dirname(abs_path) or ".", exist_ok=True)
    with open(abs_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines))
    return abs_path


def _is_usda_ascii(path: str) -> bool:
    try:
        with open(path, "rb") as handle:
            head = handle.read(128)
    except OSError:
        return False
    return head.lstrip().startswith(b"#usda 1.0")


def _native_usd_profile(profile: str) -> tuple[bool, str]:
    from . import export as export_mod

    key = profile
    if profile in ("usd_ascii", "usda", "usd"):
        key = "usd_standard"
    try:
        info = export_mod.get_export_profile(key)
    except KeyError:
        return False, "usd_standard"
    if info.get("format") != "USD" or not info.get("available"):
        return False, key
    return True, key


def _export_lod_layer(
    obj: blinder.types.Object,
    filepath: str,
    prim_path: str,
    *,
    profile: str,
    native_ready: bool,
    native_profile: str,
) -> bool:
    """Export one LOD. Returns True when Blinder's USD exporter wrote a usable ASCII layer."""
    if native_ready:
        from . import export as export_mod

        try:
            export_mod.export_asset(
                filepath,
                profile=native_profile,
                targets=[obj],
                qa_enabled=False,
                create_dirs=True,
                write_manifest=False,
            )
            if _is_usda_ascii(filepath):
                return True
        except Exception:
            pass
    _write_mesh_to_usda(obj, filepath, prim_path)
    if not _is_usda_ascii(filepath):
        raise RuntimeError(f"LOD layer {filepath!r} is not a #usda 1.0 file (profile {profile!r})")
    return False


def _pxr_open_ok(path: str) -> bool:
    from . import usd_tools

    if not usd_tools.is_usd_python_available():
        return False
    from pxr import Usd  # type: ignore[import-not-found]

    stage = Usd.Stage.Open(os.path.abspath(path))
    return stage is not None


def export_usd_lod_asset(
    target: ObjectRef,
    output_dir: str,
    *,
    name: str | None = None,
    ratios: Sequence[float] = (1.0, 0.5, 0.25),
    profile: str = "usd_ascii",
    prim_path: str = "/Asset",
    default_variant: str = "LOD0",
    clean_temp_lods: bool = True,
) -> dict[str, Any]:
    """Generate a LOD chain and a master USDA VariantSet that references each LOD layer.

    When this Blinder build includes the USD exporter, each LOD is written with it.
    Otherwise (and if a native ASCII export is unusable) each LOD is a self-contained
    `#usda 1.0` mesh layer written in Python. The master file always comes from
    `usd_tools.create_usd_variant_set`.
    """
    if not isinstance(output_dir, str) or not output_dir.strip():
        raise ValueError("output_dir must be a non-empty directory path")
    source = api.get_object(target)
    api._require_mesh(source)
    stem = _safe_stem(name or source.name)
    os.makedirs(output_dir, exist_ok=True)
    chain = generate_lod_chain(
        source,
        ratios=ratios,
        prefix=stem,
        keep_source=True,
        bake_normals=False,
    )
    native_ready, native_profile = _native_usd_profile(str(profile))
    lod_files: list[str] = []
    used_native = True
    variants: dict[str, dict[str, str]] = {}
    try:
        for entry in chain["lods"]:
            lod_obj = api.get_object(entry["name"])
            filename = f"{stem}_LOD{entry['level']}.usda"
            filepath = os.path.join(output_dir, filename)
            native_used = _export_lod_layer(
                lod_obj,
                filepath,
                prim_path,
                profile=str(profile),
                native_ready=native_ready,
                native_profile=native_profile,
            )
            used_native = used_native and native_used
            abs_file = os.path.abspath(filepath)
            lod_files.append(abs_file)
            coverage = float(entry.get("screen_coverage", _screen_coverage(entry["level"])))
            variants[f"LOD{entry['level']}"] = {
                "reference": abs_file,
                "attributes": {"float blinder:screenCoverage": coverage},
            }
        if not native_ready:
            used_native = False
        master_path = os.path.join(output_dir, f"{stem}_lods.usda")
        from . import usd_tools

        master = usd_tools.create_usd_variant_set(
            master_path,
            prim_path,
            "LOD",
            variants,
            default_variant=default_variant,
            up_axis="Y",
            meters_per_unit=1.0,
            relative_paths=True,
        )
        pxr_ok = bool(master.get("pxr_validated"))
        if pxr_ok:
            pxr_ok = all(_pxr_open_ok(path) for path in lod_files)
        elif usd_tools.is_usd_python_available():
            pxr_ok = _pxr_open_ok(master["filepath"]) and all(_pxr_open_ok(path) for path in lod_files)
    finally:
        if clean_temp_lods:
            for entry in chain["lods"]:
                lod_obj = blinder.data.objects.get(entry["name"])
                if lod_obj is not None and lod_obj != source:
                    api.delete(lod_obj)

    return {
        "master_usda": os.path.abspath(master_path),
        "lod_files": lod_files,
        "lods": chain["lods"],
        "used_native_usd_exporter": bool(used_native),
        "pxr_validated": bool(pxr_ok),
    }


def _patch_msft_lod(path: str, lod_names: Sequence[str]) -> None:
    """Add MSFT_lod on the LOD0 node and keep only that node in the scene roots."""
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:4] != b"glTF":
        raise RuntimeError(f"{path} is not a GLB file")
    json_len, json_type = struct.unpack_from("<II", data, 12)
    if json_type != 0x4E4F534A:
        raise RuntimeError(f"{path} GLB JSON chunk is missing")
    doc = json.loads(data[20 : 20 + json_len].decode("utf-8"))
    nodes = doc.get("nodes") or []
    by_name = {node.get("name"): index for index, node in enumerate(nodes) if isinstance(node, dict)}
    indices: list[int] = []
    for name in lod_names:
        if name not in by_name:
            raise RuntimeError(f"GLB is missing LOD node {name!r}")
        indices.append(by_name[name])
    if len(indices) < 2:
        raise RuntimeError("MSFT_lod needs at least two LOD nodes")
    lod0 = nodes[indices[0]]
    lod0.setdefault("extensions", {})["MSFT_lod"] = {"ids": indices[1:]}
    used = doc.setdefault("extensionsUsed", [])
    if "MSFT_lod" not in used:
        used.append("MSFT_lod")
    drop = set(indices[1:])
    for scene in doc.get("scenes") or []:
        roots = [node for node in scene.get("nodes", []) if node not in drop]
        if indices[0] not in roots:
            roots.insert(0, indices[0])
        scene["nodes"] = roots
    new_json = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    pad = (4 - (len(new_json) % 4)) % 4
    new_json += b" " * pad
    rest = data[20 + json_len :]
    total = 12 + 8 + len(new_json) + len(rest)
    out = struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<II", len(new_json), 0x4E4F534A) + new_json + rest
    with open(path, "wb") as fh:
        fh.write(out)


def export_gltf_lod_asset(
    target: ObjectRef,
    filepath: str,
    *,
    ratios: Sequence[float] = (1.0, 0.5, 0.25),
    profile: str = "gltf_glb",
    prefix: str | None = None,
    bake_normals: bool = False,
    bake_output_dir: str | None = None,
    bake_resolution: int = 64,
) -> dict[str, Any]:
    """Export a LOD chain as one GLB and record the lower LODs with MSFT_lod.

    Objects keep the ``_LOD`` names. The scene root is LOD0. LOD1 and later are
    listed in that node's ``MSFT_lod.ids`` and are not extra scene roots.
    """
    from .export import export_asset

    source = api.get_object(target)
    chain = generate_lod_chain(
        source,
        ratios=ratios,
        prefix=prefix or source.name,
        keep_source=True,
        bake_normals=bake_normals,
        bake_output_dir=bake_output_dir,
        bake_resolution=bake_resolution,
    )
    names = [entry["name"] for entry in chain["lods"]]
    written = export_asset(filepath, profile=profile, targets=names, qa_enabled=False, auto_uv=False)
    _patch_msft_lod(written["filepath"], names)
    digest = hashlib.sha256()
    with open(written["filepath"], "rb") as fh:
        digest.update(fh.read())
    written["sha256"] = digest.hexdigest()
    written["size_bytes"] = os.path.getsize(written["filepath"])
    written["lods"] = chain["lods"]
    written["extensions"] = ["MSFT_lod"]
    return written


def apply_object_optimize(target: ObjectRef, spec: dict[str, Any]) -> dict[str, Any]:
    """Apply a Scene IR optimize block in place: cleanup, then decimate, then remesh."""
    obj = api.get_object(target)
    api._require_mesh(obj)
    validated = validate_optimize_spec(spec, object_name=obj.name)
    applied: dict[str, Any] = {}
    if isinstance(validated.get("cleanup"), dict):
        applied["cleanup"] = cleanup_mesh(obj, **validated["cleanup"])
    if isinstance(validated.get("decimate"), dict) and validated["decimate"]:
        applied["decimate"] = decimate_mesh(obj, **validated["decimate"])
    elif isinstance(validated.get("decimate"), dict) and not validated["decimate"]:
        pass
    if isinstance(validated.get("remesh"), dict):
        kwargs = dict(validated["remesh"])
        applied["remesh"] = remesh_voxel(obj, **kwargs)
    return applied


def rpc_view(result: dict[str, Any]) -> dict[str, Any]:
    """Replace live Blinder objects with their names for JSON-RPC responses."""
    import blinder
    out = dict(result)
    for key in ("object", "source"):
        value = out.get(key)
        if isinstance(value, blinder.types.Object):
            try:
                out[key] = value.name
            except ReferenceError:
                out[key] = None
    for key in ("before", "after", "attempted_after", "topology_delta"):
        value = out.get(key)
        if isinstance(value, dict):
            out[key] = dict(value)
    lods = out.get("lods")
    if isinstance(lods, list):
        out["lods"] = [dict(entry) for entry in lods]
    return out


__all__ = [
    "cleanup_mesh",
    "decimate_mesh",
    "repair_mesh",
    "export_gltf_lod_asset",
    "export_usd_lod_asset",
    "generate_lod_chain",
    "remesh_voxel",
]
