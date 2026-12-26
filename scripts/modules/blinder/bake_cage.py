# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Automatic bake cage generation with self-intersection clamping and ray-coverage QA."""

from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

import blinder
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import api


def _safe_slug(name: str) -> str:
    slug = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in str(name))
    return slug.strip("_") or "slot"


def _all_material_slot_entries(
    target_obj: blinder.types.Object,
) -> list[tuple[int, str, blinder.types.Material | None]]:
    """Return `(slot_index, display_key, material)` for every material slot on `target_obj`."""
    mesh = api._require_mesh(target_obj)
    mats = list(mesh.materials)
    if not mats:
        return [(0, target_obj.name, None)]

    raw_names = [mat.name if mat is not None else f"slot_{idx}" for idx, mat in enumerate(mats)]
    counts: dict[str, int] = {}
    for name in raw_names:
        counts[name] = counts.get(name, 0) + 1

    entries: list[tuple[int, str, blinder.types.Material | None]] = []
    seen_name_hits: dict[str, int] = {}
    for idx, (mat, base_name) in enumerate(zip(mats, raw_names)):
        if counts[base_name] > 1:
            hit = seen_name_hits.get(base_name, 0)
            seen_name_hits[base_name] = hit + 1
            key = base_name if hit == 0 else f"{base_name}#slot{idx}"
        else:
            key = base_name
        entries.append((idx, key, mat))
    return entries


def _match_slot_spec(
    target_obj: blinder.types.Object,
    entries: list[tuple[int, str, blinder.types.Material | None]],
    spec: str | int,
) -> list[int]:
    num_slots = len(entries)
    if isinstance(spec, bool):
        raise TypeError(f"Material slot specifier must be int or str, got bool ({spec!r})")
    if isinstance(spec, int):
        if spec < 0 or spec >= num_slots:
            raise ValueError(
                f"Material slot index {spec} out of range for {target_obj.name!r} (0..{num_slots - 1})"
            )
        return [spec]
    if isinstance(spec, str):
        exact_key = [idx for idx, key, _mat in entries if key == spec]
        if exact_key:
            return exact_key
        by_mat_name = [idx for idx, _key, mat in entries if mat is not None and mat.name == spec]
        if by_mat_name:
            return by_mat_name
        if spec.isdigit():
            idx = int(spec)
            if 0 <= idx < num_slots:
                return [idx]
        raise KeyError(f"Material slot {spec!r} not found on {target_obj.name!r}")
    raise TypeError(f"Material slot specifier must be int or str, got {type(spec).__name__}")


def resolve_material_slots(
    target_obj: blinder.types.Object,
    material_slots: Sequence[str | int] | None = None,
) -> list[tuple[int, str, blinder.types.Material | None]]:
    """Resolve `material_slots` (names or indices) against `target_obj`."""
    entries = _all_material_slot_entries(target_obj)
    if material_slots is None:
        return entries
    if isinstance(material_slots, (str, bytes)) or not isinstance(material_slots, Sequence):
        raise TypeError("material_slots must be a sequence of material names or slot indices")
    if len(material_slots) == 0:
        raise ValueError("material_slots must not be empty when provided")

    by_idx = {idx: entry for idx, entry in enumerate(entries)}
    selected: list[tuple[int, str, blinder.types.Material | None]] = []
    seen: set[int] = set()
    for spec in material_slots:
        for idx in _match_slot_spec(target_obj, entries, spec):
            if idx not in seen:
                seen.add(idx)
                selected.append(by_idx[idx])
    return selected


def resolve_slot_mapping(
    target_obj: blinder.types.Object,
    mapping: dict[str | int, Any] | None,
    *,
    param_name: str,
) -> dict[int, Any]:
    """Resolve a `{slot_name_or_index: value}` dict to `{slot_index: value}`."""
    if mapping is None:
        return {}
    if not isinstance(mapping, dict):
        raise TypeError(f"{param_name} must be a dict keyed by material name or slot index")
    entries = _all_material_slot_entries(target_obj)
    resolved: dict[int, Any] = {}
    for key, value in mapping.items():
        for idx in _match_slot_spec(target_obj, entries, key):
            resolved[idx] = value
    return resolved


def _extract_world_triangles(
    obj: blinder.types.Object,
    *,
    evaluated: bool = True,
    depsgraph: blinder.types.Depsgraph | None = None,
) -> tuple[list[Vector], list[Vector], list[tuple[int, int, int]], list[int], list[Vector]]:
    """Extract `(world_verts, smooth_normals, tris, tri_slots, tri_normals)` from `obj`."""
    api._require_mesh(obj)
    if evaluated:
        dg = depsgraph if depsgraph is not None else blinder.context.evaluated_depsgraph_get()
        eval_obj = obj.evaluated_get(dg)
        eval_mesh = eval_obj.to_mesh()
        world_mat = eval_obj.matrix_world.copy()
        cleanup_obj = eval_obj
    else:
        eval_mesh = obj.data
        world_mat = obj.matrix_world.copy()
        cleanup_obj = None

    try:
        eval_mesh.calc_loop_triangles()
        world_verts = [world_mat @ v.co for v in eval_mesh.vertices]
        num_verts = len(world_verts)
        tris: list[tuple[int, int, int]] = []
        tri_slots: list[int] = []
        tri_normals: list[Vector] = []
        accum = [Vector((0.0, 0.0, 0.0)) for _ in range(num_verts)]

        for lt in eval_mesh.loop_triangles:
            a, b, c = int(lt.vertices[0]), int(lt.vertices[1]), int(lt.vertices[2])
            tris.append((a, b, c))
            tri_slots.append(int(lt.material_index))
            e1 = world_verts[b] - world_verts[a]
            e2 = world_verts[c] - world_verts[a]
            cross = e1.cross(e2)
            length = cross.length
            if length > 1e-12:
                n = cross / length
            else:
                n = Vector((0.0, 0.0, 0.0))
            tri_normals.append(n)
            # Area-weighted smooth normal accumulation.
            accum[a] += cross
            accum[b] += cross
            accum[c] += cross

        inv_t = world_mat.inverted_safe().transposed().to_3x3()
        smooth_normals: list[Vector] = []
        for idx in range(num_verts):
            if accum[idx].length > 1e-12:
                smooth_normals.append(accum[idx].normalized())
            else:
                raw_n = inv_t @ eval_mesh.vertices[idx].normal
                smooth_normals.append(raw_n.normalized() if raw_n.length > 1e-12 else Vector((0.0, 0.0, 1.0)))

        return world_verts, smooth_normals, tris, tri_slots, tri_normals
    finally:
        if cleanup_obj is not None:
            cleanup_obj.to_mesh_clear()


def _compute_cage_normals(
    mesh: blinder.types.Mesh,
    world_verts: list[Vector],
    tris: list[tuple[int, int, int]],
    world_mat: Any,
    *,
    smooth_normals: bool,
) -> list[Vector]:
    num_verts = len(world_verts)
    inv_t = world_mat.inverted_safe().transposed().to_3x3()
    if not smooth_normals:
        out: list[Vector] = []
        for v in mesh.vertices:
            n = inv_t @ v.normal
            out.append(n.normalized() if n.length > 1e-12 else Vector((0.0, 0.0, 1.0)))
        return out

    accum = [Vector((0.0, 0.0, 0.0)) for _ in range(num_verts)]
    for a, b, c in tris:
        va, vb, vc = world_verts[a], world_verts[b], world_verts[c]
        cross = (vb - va).cross(vc - va)
        if cross.length <= 1e-12:
            continue
        unit_n = cross.normalized()
        # Corner-angle weighting keeps cage extrusion symmetric on irregular triangulations.
        for vi, p0, p1, p2 in ((a, va, vb, vc), (b, vb, vc, va), (c, vc, va, vb)):
            u1 = p1 - p0
            u2 = p2 - p0
            if u1.length > 1e-12 and u2.length > 1e-12:
                angle = u1.angle(u2, 0.0)
                accum[vi] += unit_n * angle

    base_normals: list[Vector] = []
    for idx in range(num_verts):
        if accum[idx].length > 1e-12:
            base_normals.append(accum[idx].normalized())
        else:
            raw_n = inv_t @ mesh.vertices[idx].normal
            base_normals.append(raw_n.normalized() if raw_n.length > 1e-12 else Vector((0.0, 0.0, 1.0)))

    # Weld normals across split-seam duplicate vertices at identical world positions so hard seams stay watertight.
    pos_groups: dict[tuple[int, int, int], list[int]] = {}
    for idx, co in enumerate(world_verts):
        key = (round(co.x * 1e5), round(co.y * 1e5), round(co.z * 1e5))
        pos_groups.setdefault(key, []).append(idx)

    result = list(base_normals)
    for indices in pos_groups.values():
        if len(indices) <= 1:
            continue
        for vi in indices:
            ni = base_normals[vi]
            avg = Vector((0.0, 0.0, 0.0))
            for vj in indices:
                nj = base_normals[vj]
                if ni.dot(nj) > -0.25:
                    avg += nj
            if avg.length > 1e-12:
                result[vi] = avg.normalized()
    return result


def _detect_self_intersections(
    base_verts: list[Vector],
    cage_verts: list[Vector],
    normals: list[Vector],
    extrusions: list[float],
    tris: list[tuple[int, int, int]],
    base_tri_cross: list[Vector],
    bvh_base: BVHTree,
    vert_tris: list[set[int]],
) -> tuple[int, set[int], dict[int, float]]:
    """Detect cage self-intersections, pass-through crossovers, and inverted faces.

    Returns `(total_count, problem_vertices, crossover_hit_distances_by_vertex)`.
    """
    bvh_cage = BVHTree.FromPolygons(cage_verts, tris)

    problem_verts: set[int] = set()
    cage_overlap_count = 0
    for i, j in bvh_cage.overlap(bvh_cage):
        if i >= j:
            continue
        ti = tris[i]
        tj = tris[j]
        if (
            ti[0] in tj
            or ti[1] in tj
            or ti[2] in tj
        ):
            continue
        cage_overlap_count += 1
        problem_verts.update(ti)
        problem_verts.update(tj)

    base_overlap_count = 0
    for ci, bi in bvh_cage.overlap(bvh_base):
        tc = tris[ci]
        tb = tris[bi]
        if (
            tc[0] in tb
            or tc[1] in tb
            or tc[2] in tb
        ):
            continue
        base_overlap_count += 1
        problem_verts.update(tc)

    crossover_hits: dict[int, float] = {}
    for v_idx, d in enumerate(extrusions):
        if d <= 1e-7:
            continue
        n = normals[v_idx]
        eps = min(d * 0.05, 1e-5)
        origin = base_verts[v_idx] + n * eps
        ray_len = max(d - 2.0 * eps, 0.0)
        if ray_len <= 1e-9:
            continue
        incident = vert_tris[v_idx]

        _loc, _nor, hit_idx, hit_dist = bvh_base.ray_cast(origin, n, ray_len)
        if hit_idx is not None and hit_idx not in incident and hit_dist is not None:
            actual = float(hit_dist) + eps
            prev = crossover_hits.get(v_idx)
            if prev is None or actual < prev:
                crossover_hits[v_idx] = actual
            problem_verts.add(v_idx)
            problem_verts.update(tris[hit_idx])

        _loc, _nor, hit_idx, hit_dist = bvh_cage.ray_cast(origin, n, ray_len)
        if hit_idx is not None and hit_idx not in incident and hit_dist is not None:
            actual = float(hit_dist) + eps
            prev = crossover_hits.get(v_idx)
            if prev is None or actual < prev:
                crossover_hits[v_idx] = actual
            problem_verts.add(v_idx)
            problem_verts.update(tris[hit_idx])

    inverted_count = 0
    for ti_idx, (a, b, c) in enumerate(tris):
        ref_cross = base_tri_cross[ti_idx]
        if ref_cross.length_squared <= 1e-20:
            continue
        cur_cross = (cage_verts[b] - cage_verts[a]).cross(cage_verts[c] - cage_verts[a])
        if cur_cross.dot(ref_cross) <= 0.0:
            inverted_count += 1
            problem_verts.add(a)
            problem_verts.add(b)
            problem_verts.add(c)

    total = cage_overlap_count + base_overlap_count + len(crossover_hits) + inverted_count
    return total, problem_verts, crossover_hits


def _bbox_diagonal(coords: Sequence[Vector]) -> float:
    if not coords:
        return 0.0
    xs = [c.x for c in coords]
    ys = [c.y for c in coords]
    zs = [c.z for c in coords]
    return math.sqrt((max(xs) - min(xs)) ** 2 + (max(ys) - min(ys)) ** 2 + (max(zs) - min(zs)) ** 2)


def generate_bake_cage(
    target: api.ObjectRef,
    *,
    extrusion: float | None = None,
    material_slots: Sequence[str | int] | None = None,
    per_material_extrusion: dict[str | int, float] | None = None,
    smooth_normals: bool = True,
    clamp_self_intersections: bool = True,
    auto_scale_factor: float = 0.015,
    name: str | None = None,
) -> dict[str, Any]:
    """Generate a topology-matched bake cage mesh for `target` with optional self-intersection clamping."""
    target_obj = api.get_object(target)
    mesh = api._require_mesh(target_obj)
    if len(mesh.vertices) == 0 or len(mesh.polygons) == 0:
        raise ValueError(f"Target mesh {target_obj.name!r} has no geometry for cage generation")

    if extrusion is not None:
        if isinstance(extrusion, bool) or not isinstance(extrusion, (int, float)):
            raise TypeError("extrusion must be a non-negative number or None")
        extrusion_val: float | None = float(extrusion)
        if not math.isfinite(extrusion_val) or extrusion_val < 0.0:
            raise ValueError(f"extrusion must be finite and >= 0, got {extrusion!r}")
    else:
        extrusion_val = None

    if isinstance(auto_scale_factor, bool) or not isinstance(auto_scale_factor, (int, float)):
        raise TypeError("auto_scale_factor must be a positive number")
    scale_factor = float(auto_scale_factor)
    if not math.isfinite(scale_factor) or scale_factor <= 0.0:
        raise ValueError(f"auto_scale_factor must be > 0, got {auto_scale_factor!r}")

    if not isinstance(smooth_normals, bool) or not isinstance(clamp_self_intersections, bool):
        raise TypeError("smooth_normals and clamp_self_intersections must be booleans")

    all_entries = _all_material_slot_entries(target_obj)
    active_entries = resolve_material_slots(target_obj, material_slots)
    active_slot_indices = {idx for idx, _key, _mat in active_entries}
    per_mat_ext_raw = resolve_slot_mapping(
        target_obj, per_material_extrusion, param_name="per_material_extrusion"
    )
    per_mat_ext: dict[int, float] = {}
    for slot_idx, val in per_mat_ext_raw.items():
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise TypeError(f"per_material_extrusion[{slot_idx}] must be a non-negative number")
        fval = float(val)
        if not math.isfinite(fval) or fval < 0.0:
            raise ValueError(f"per_material_extrusion[{slot_idx}] must be finite and >= 0, got {val!r}")
        per_mat_ext[slot_idx] = fval

    api.sync()
    world_mat = target_obj.matrix_world.copy()
    inv_world = world_mat.inverted_safe()
    world_verts = [world_mat @ v.co for v in mesh.vertices]
    num_verts = len(world_verts)

    mesh.calc_loop_triangles()
    tris = [(int(lt.vertices[0]), int(lt.vertices[1]), int(lt.vertices[2])) for lt in mesh.loop_triangles]
    base_tri_cross = [(world_verts[b] - world_verts[a]).cross(world_verts[c] - world_verts[a]) for a, b, c in tris]

    vert_tris: list[set[int]] = [set() for _ in range(num_verts)]
    for ti_idx, (a, b, c) in enumerate(tris):
        vert_tris[a].add(ti_idx)
        vert_tris[b].add(ti_idx)
        vert_tris[c].add(ti_idx)

    vert_slots: list[set[int]] = [set() for _ in range(num_verts)]
    slot_verts: dict[int, set[int]] = {idx: set() for idx, _k, _m in all_entries}
    slot_face_counts: dict[int, int] = {idx: 0 for idx, _k, _m in all_entries}
    for poly in mesh.polygons:
        s_idx = int(poly.material_index) if len(mesh.materials) > 0 else 0
        if s_idx not in slot_verts:
            slot_verts[s_idx] = set()
            slot_face_counts[s_idx] = 0
        slot_face_counts[s_idx] += 1
        for vi in poly.vertices:
            vert_slots[vi].add(s_idx)
            slot_verts[s_idx].add(vi)

    edge_sum = [0.0] * num_verts
    edge_cnt = [0] * num_verts
    for edge in mesh.edges:
        v0, v1 = int(edge.vertices[0]), int(edge.vertices[1])
        elen = (world_verts[v1] - world_verts[v0]).length
        edge_sum[v0] += elen
        edge_cnt[v0] += 1
        edge_sum[v1] += elen
        edge_cnt[v1] += 1
    vert_edge_len = [edge_sum[i] / edge_cnt[i] if edge_cnt[i] > 0 else 0.0 for i in range(num_verts)]

    normals = _compute_cage_normals(mesh, world_verts, tris, world_mat, smooth_normals=smooth_normals)
    mesh_diag = max(_bbox_diagonal(world_verts), 1e-4)

    slot_base_ext: dict[int, float] = {}
    for s_idx, vset in slot_verts.items():
        if s_idx in per_mat_ext:
            slot_base_ext[s_idx] = per_mat_ext[s_idx]
        elif extrusion_val is not None:
            slot_base_ext[s_idx] = extrusion_val
        else:
            s_diag = _bbox_diagonal([world_verts[vi] for vi in vset]) if vset else mesh_diag
            if s_diag <= 1e-6:
                s_diag = mesh_diag
            slot_base_ext[s_idx] = max(s_diag * scale_factor, 1e-4)

    d_init = [0.0] * num_verts
    for vi in range(num_verts):
        v_active = vert_slots[vi] & active_slot_indices
        if not v_active:
            if material_slots is None and not vert_slots[vi]:
                d_init[vi] = extrusion_val if extrusion_val is not None else max(mesh_diag * scale_factor, 1e-4)
            else:
                d_init[vi] = 0.0
            continue
        base_d = min(slot_base_ext[s] for s in v_active)
        explicit = extrusion_val is not None or any(s in per_mat_ext for s in v_active)
        if not explicit and vert_edge_len[vi] > 1e-6:
            # Keep automatic extrusion proportional to local feature density without collapsing coarse faces.
            base_d = min(base_d, max(base_d * 0.35, vert_edge_len[vi] * 2.0))
        d_init[vi] = base_d

    bvh_base = BVHTree.FromPolygons(world_verts, tris)
    cage_verts_init = [world_verts[i] + normals[i] * d_init[i] for i in range(num_verts)]
    intersections_before, problem_verts, crossover_hits = _detect_self_intersections(
        world_verts,
        cage_verts_init,
        normals,
        d_init,
        tris,
        base_tri_cross,
        bvh_base,
        vert_tris,
    )

    d_cur = list(d_init)
    cage_verts = cage_verts_init
    intersections_after = intersections_before

    if clamp_self_intersections:
        # Phase 1: proactive opposing-surface clearance cap along outward vertex normals.
        clearance_changed = False
        for vi in range(num_verts):
            d = d_cur[vi]
            if d <= 1e-7:
                continue
            n = normals[vi]
            eps = min(d * 0.05, 1e-5)
            origin = world_verts[vi] + n * eps
            probe_dist = d * 2.5
            _loc, _nor, hit_idx, hit_dist = bvh_base.ray_cast(origin, n, probe_dist)
            if hit_idx is not None and hit_idx not in vert_tris[vi] and hit_dist is not None:
                clearance = float(hit_dist) + eps
                safe_d = max(0.0, 0.42 * clearance)
                if safe_d < d:
                    d_cur[vi] = safe_d if safe_d >= 1e-7 else 0.0
                    clearance_changed = True

        if clearance_changed or intersections_before > 0:
            for _iteration in range(24):
                cage_verts = [world_verts[i] + normals[i] * d_cur[i] for i in range(num_verts)]
                intersections_after, problem_verts, crossover_hits = _detect_self_intersections(
                    world_verts,
                    cage_verts,
                    normals,
                    d_cur,
                    tris,
                    base_tri_cross,
                    bvh_base,
                    vert_tris,
                )
                if intersections_after == 0:
                    break
                changed = False
                for vi, hit_d in crossover_hits.items():
                    if d_cur[vi] > 0.0:
                        target_d = min(d_cur[vi] * 0.5, max(0.0, 0.42 * hit_d))
                        new_d = 0.0 if target_d < 1e-7 else target_d
                        if new_d < d_cur[vi]:
                            d_cur[vi] = new_d
                            changed = True
                for vi in problem_verts:
                    if vi in crossover_hits:
                        continue
                    if d_cur[vi] > 0.0:
                        target_d = d_cur[vi] * 0.5
                        new_d = 0.0 if target_d < 1e-7 else target_d
                        if new_d < d_cur[vi]:
                            d_cur[vi] = new_d
                            changed = True
                if not changed:
                    break

    clamped_mask = [d_cur[i] < d_init[i] - 1e-9 for i in range(num_verts)]
    clamped_vertices = sum(1 for flag in clamped_mask if flag)

    cage_name = name.strip() if isinstance(name, str) and name.strip() else f"{target_obj.name}_BakeCage"
    cage_mesh = mesh.copy()
    cage_mesh.name = cage_name
    flat_coords = np.empty(num_verts * 3, dtype=np.float32)
    for idx, wco in enumerate(cage_verts):
        lco = inv_world @ wco
        flat_coords[idx * 3] = lco.x
        flat_coords[idx * 3 + 1] = lco.y
        flat_coords[idx * 3 + 2] = lco.z
    cage_mesh.vertices.foreach_set("co", flat_coords)
    cage_mesh.update()

    cage_obj = blinder.data.objects.new(cage_name, cage_mesh)
    cage_obj.matrix_world = world_mat
    target_collections = list(target_obj.users_collection)
    collection = target_collections[0] if target_collections else blinder.context.scene.collection
    collection.objects.link(cage_obj)
    cage_obj.hide_viewport = False
    try:
        cage_obj.hide_set(False)
    except Exception:
        pass
    cage_obj.hide_render = True
    cage_obj.display_type = "WIRE"
    api.sync()

    active_vert_indices = sorted({vi for s_idx in active_slot_indices for vi in slot_verts.get(s_idx, ())})
    if not active_vert_indices:
        active_vert_indices = list(range(num_verts))
    active_ext = np.array([d_cur[vi] for vi in active_vert_indices], dtype=np.float64)

    by_material: dict[str, dict[str, Any]] = {}
    for s_idx, mat_key, mat in active_entries:
        vlist = sorted(slot_verts.get(s_idx, ()))
        if vlist:
            arr = np.array([d_cur[vi] for vi in vlist], dtype=np.float64)
            s_min = round(float(np.min(arr)), 6)
            s_max = round(float(np.max(arr)), 6)
            s_med = round(float(np.median(arr)), 6)
            s_clamped = sum(1 for vi in vlist if clamped_mask[vi])
        else:
            s_min = s_max = s_med = 0.0
            s_clamped = 0
        by_material[mat_key] = {
            "slot_index": s_idx,
            "material": mat.name if mat is not None else None,
            "face_count": int(slot_face_counts.get(s_idx, 0)),
            "vertex_count": len(vlist),
            "extrusion_min": s_min,
            "extrusion_max": s_max,
            "extrusion_median": s_med,
            "clamped_vertices": s_clamped,
        }

    return {
        "cage_object": cage_obj.name,
        "target": target_obj.name,
        "vertex_count": len(cage_mesh.vertices),
        "face_count": len(cage_mesh.polygons),
        "extrusion_min": round(float(np.min(active_ext)), 6),
        "extrusion_max": round(float(np.max(active_ext)), 6),
        "extrusion_median": round(float(np.median(active_ext)), 6),
        "clamped_vertices": clamped_vertices,
        "self_intersections_before": int(intersections_before),
        "self_intersections_after": int(intersections_after),
        "by_material": by_material,
    }


def _barycentric_samples(samples_per_face: int) -> list[tuple[float, float, float]]:
    if samples_per_face <= 1:
        return [(1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)]
    if samples_per_face == 4:
        return [
            (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0),
            (0.6, 0.2, 0.2),
            (0.2, 0.6, 0.2),
            (0.2, 0.2, 0.6),
        ]
    pts: list[tuple[float, float, float]] = [(1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)]
    rings = max(2, int(math.ceil(math.sqrt(samples_per_face))))
    for i in range(rings):
        for j in range(rings - i):
            u = (i + 0.33) / float(rings)
            v = (j + 0.33) / float(rings)
            w = 1.0 - u - v
            if w > 0.02 and u > 0.02 and v > 0.02:
                pts.append((u, v, w))
            if len(pts) >= samples_per_face:
                return pts
    return pts


def _summarize_ray_stats(
    hit_count: int,
    miss_count: int,
    backface_hit_count: int,
    distances: list[float],
) -> dict[str, Any]:
    total = hit_count + miss_count
    hit_rate = round(float(hit_count) / float(total), 6) if total > 0 else 0.0
    if distances:
        arr = np.asarray(distances, dtype=np.float64)
        p50: float | None = round(float(np.percentile(arr, 50)), 6)
        p95: float | None = round(float(np.percentile(arr, 95)), 6)
        dmax: float | None = round(float(np.max(arr)), 6)
    else:
        p50 = p95 = dmax = None
    return {
        "hit_rate": hit_rate,
        "hit_count": int(hit_count),
        "miss_count": int(miss_count),
        "total_samples": int(total),
        "backface_hit_count": int(backface_hit_count),
        "hit_distance_p50": p50,
        "hit_distance_p95": p95,
        "hit_distance_max": dmax,
    }


def _resolve_source_list(value: Any, target_obj: blinder.types.Object) -> list[blinder.types.Object]:
    if isinstance(value, (str, blinder.types.Object)):
        objs = [api.get_object(value)]
    else:
        objs = api._resolve_objects(value)
    if not objs:
        raise ValueError("Source object list must not be empty")
    if any(obj == target_obj for obj in objs):
        raise ValueError("Source objects must not include the target object itself")
    for obj in objs:
        api._require_mesh(obj)
    return objs


def analyze_bake_coverage(
    target: api.ObjectRef,
    source_objects: Iterable[api.ObjectRef] | None = None,
    *,
    cage_object: api.ObjectRef | None = None,
    cage_extrusion: float = 0.05,
    max_ray_distance: float = 0.0,
    material_slots: Sequence[str | int] | None = None,
    source_map: dict[str | int, Sequence[api.ObjectRef]] | None = None,
    samples_per_face: int | None = None,
) -> dict[str, Any]:
    """Evaluate world-space BVH ray coverage from cage/extruded target onto `source_objects`."""
    target_obj = api.get_object(target)
    api._require_mesh(target_obj)

    if isinstance(cage_extrusion, bool) or not isinstance(cage_extrusion, (int, float)):
        raise TypeError("cage_extrusion must be a number")
    if isinstance(max_ray_distance, bool) or not isinstance(max_ray_distance, (int, float)):
        raise TypeError("max_ray_distance must be a number")
    ext_val = float(cage_extrusion)
    max_dist_val = float(max_ray_distance)
    if not math.isfinite(ext_val) or ext_val < 0.0:
        raise ValueError(f"cage_extrusion must be finite and >= 0, got {cage_extrusion!r}")
    if not math.isfinite(max_dist_val) or max_dist_val < 0.0:
        raise ValueError(f"max_ray_distance must be finite and >= 0, got {max_ray_distance!r}")

    if samples_per_face is not None:
        if isinstance(samples_per_face, bool) or not isinstance(samples_per_face, int) or samples_per_face < 1:
            raise ValueError("samples_per_face must be a positive integer")

    active_entries = resolve_material_slots(target_obj, material_slots)
    default_sources: list[blinder.types.Object] = []
    if source_objects is not None:
        default_sources = _resolve_source_list(source_objects, target_obj)

    raw_source_map = resolve_slot_mapping(target_obj, source_map, param_name="source_map")
    resolved_source_map: dict[int, list[blinder.types.Object]] = {
        slot_idx: _resolve_source_list(src_val, target_obj) for slot_idx, src_val in raw_source_map.items()
    }

    slot_sources_by_idx: dict[int, list[blinder.types.Object]] = {}
    unique_sources: dict[str, blinder.types.Object] = {}
    for slot_idx, _mat_key, _mat in active_entries:
        srcs = resolved_source_map.get(slot_idx, default_sources)
        slot_sources_by_idx[slot_idx] = srcs
        for src in srcs:
            unique_sources[src.name] = src

    if not unique_sources:
        raise ValueError("analyze_bake_coverage requires source_objects or source_map")

    cage_obj = api.get_object(cage_object) if cage_object is not None else None
    if cage_obj is not None:
        api._require_mesh(cage_obj)

    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    t_verts, t_normals, t_tris, t_slots, t_tri_normals = _extract_world_triangles(
        target_obj, evaluated=True, depsgraph=depsgraph
    )

    c_verts: list[Vector] | None = None
    c_tris: list[tuple[int, int, int]] | None = None
    if cage_obj is not None:
        c_verts, _cn, c_tris, _cs, _ctn = _extract_world_triangles(
            cage_obj, evaluated=True, depsgraph=depsgraph
        )
        if len(c_tris) != len(t_tris):
            raise ValueError(
                f"Cage object {cage_obj.name!r} triangle count ({len(c_tris)}) does not match "
                f"target {target_obj.name!r} ({len(t_tris)})"
            )

    source_bvhs: dict[str, tuple[BVHTree, list[Vector]]] = {}
    for s_name, s_obj in unique_sources.items():
        sv, _sn, st, _ss, stn = _extract_world_triangles(s_obj, evaluated=True, depsgraph=depsgraph)
        source_bvhs[s_name] = (BVHTree.FromPolygons(sv, st), stn)

    active_slot_set = {idx for idx, _k, _m in active_entries}
    has_materials = len(target_obj.data.materials) > 0
    tris_by_slot: dict[int, list[int]] = {idx: [] for idx, _k, _m in active_entries}
    active_tri_count = 0
    for ti_idx, s_idx in enumerate(t_slots):
        eff_slot = s_idx if has_materials else 0
        if eff_slot in active_slot_set:
            tris_by_slot[eff_slot].append(ti_idx)
            active_tri_count += 1

    spf = samples_per_face if samples_per_face is not None else (4 if active_tri_count <= 5000 else 1)
    bary_points = _barycentric_samples(spf)
    ray_limit = max_dist_val if max_dist_val > 0.0 else 1e30

    total_hits = 0
    total_misses = 0
    total_backfaces = 0
    all_distances: list[float] = []
    by_material: dict[str, dict[str, Any]] = {}

    for slot_idx, mat_key, mat in active_entries:
        slot_srcs = slot_sources_by_idx[slot_idx]
        slot_bvh_list = [source_bvhs[s.name] for s in slot_srcs]
        s_hits = 0
        s_misses = 0
        s_backfaces = 0
        s_distances: list[float] = []

        for ti_idx in tris_by_slot.get(slot_idx, ()):
            ta, tb, tc = t_tris[ti_idx]
            p0, p1, p2 = t_verts[ta], t_verts[tb], t_verts[tc]
            n0, n1, n2 = t_normals[ta], t_normals[tb], t_normals[tc]
            f_norm = t_tri_normals[ti_idx]

            if c_verts is not None and c_tris is not None:
                ca, cb, cc = c_tris[ti_idx]
                cp0, cp1, cp2 = c_verts[ca], c_verts[cb], c_verts[cc]
            else:
                cp0 = cp1 = cp2 = None

            for w0, w1, w2 in bary_points:
                pt = p0 * w0 + p1 * w1 + p2 * w2
                interp_n = n0 * w0 + n1 * w1 + n2 * w2
                if interp_n.length > 1e-12:
                    interp_n.normalize()
                elif f_norm.length > 1e-12:
                    interp_n = f_norm
                else:
                    interp_n = Vector((0.0, 0.0, 1.0))

                if cp0 is not None and cp1 is not None and cp2 is not None:
                    pc = cp0 * w0 + cp1 * w1 + cp2 * w2
                    delta = pt - pc
                    if delta.length > 1e-8:
                        ray_origin = pc
                        ray_dir = delta.normalized()
                    else:
                        ray_origin = pt + interp_n * 1e-5
                        ray_dir = -interp_n
                else:
                    ray_origin = pt + interp_n * ext_val
                    ray_dir = -interp_n

                best_dist: float | None = None
                best_normal: Vector | None = None
                for bvh, stn in slot_bvh_list:
                    _loc, _nor, hit_idx, hit_dist = bvh.ray_cast(ray_origin, ray_dir, ray_limit)
                    if hit_idx is not None and hit_dist is not None:
                        d_val = float(hit_dist)
                        if best_dist is None or d_val < best_dist:
                            best_dist = d_val
                            best_normal = stn[hit_idx]

                if best_dist is not None:
                    s_hits += 1
                    s_distances.append(best_dist)
                    if best_normal is not None and ray_dir.dot(best_normal) > 0.0:
                        s_backfaces += 1
                else:
                    s_misses += 1

        total_hits += s_hits
        total_misses += s_misses
        total_backfaces += s_backfaces
        all_distances.extend(s_distances)

        slot_summary = _summarize_ray_stats(s_hits, s_misses, s_backfaces, s_distances)
        slot_summary["slot_index"] = slot_idx
        slot_summary["material"] = mat.name if mat is not None else None
        slot_summary["sources"] = [s.name for s in slot_srcs]
        by_material[mat_key] = slot_summary

    summary = _summarize_ray_stats(total_hits, total_misses, total_backfaces, all_distances)
    return {
        "target": target_obj.name,
        "sources": list(unique_sources.keys()),
        "cage_object": cage_obj.name if cage_obj is not None else None,
        "cage_extrusion": ext_val,
        "max_ray_distance": max_dist_val,
        **summary,
        "by_material": by_material,
    }


def analyze_normal_map_coverage(
    target_obj: blinder.types.Object,
    uv_layer_name: str,
    pixels_rgba: np.ndarray,
    *,
    slot_indices: set[int] | None = None,
) -> dict[str, Any]:
    """Compute UV texel fill & tangent-normal validity diagnostics on a baked normal buffer."""
    mesh = api._require_mesh(target_obj)
    uv_layer = mesh.uv_layers.get(uv_layer_name)
    if uv_layer is None:
        return {"uv_texel_count": 0, "unbaked_uv_texel_ratio": 0.0, "valid_normal_ratio": 0.0}

    h, w = int(pixels_rgba.shape[0]), int(pixels_rgba.shape[1])
    mesh.calc_loop_triangles()
    uv_mask = np.zeros((h, w), dtype=bool)
    has_materials = len(mesh.materials) > 0

    for lt in mesh.loop_triangles:
        eff_slot = int(lt.material_index) if has_materials else 0
        if slot_indices is not None and eff_slot not in slot_indices:
            continue
        l0, l1, l2 = int(lt.loops[0]), int(lt.loops[1]), int(lt.loops[2])
        u0, v0 = float(uv_layer.data[l0].uv[0]), float(uv_layer.data[l0].uv[1])
        u1, v1 = float(uv_layer.data[l1].uv[0]), float(uv_layer.data[l1].uv[1])
        u2, v2 = float(uv_layer.data[l2].uv[0]), float(uv_layer.data[l2].uv[1])

        x0, y0 = u0 * w, v0 * h
        x1, y1 = u1 * w, v1 * h
        x2, y2 = u2 * w, v2 * h

        min_x = max(0, int(math.floor(min(x0, x1, x2))))
        max_x = min(w - 1, int(math.ceil(max(x0, x1, x2))))
        min_y = max(0, int(math.floor(min(y0, y1, y2))))
        max_y = min(h - 1, int(math.ceil(max(y0, y1, y2))))
        if min_x > max_x or min_y > max_y:
            continue

        denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(denom) <= 1e-12:
            continue

        xs = np.arange(min_x, max_x + 1, dtype=np.float64) + 0.5
        ys = np.arange(min_y, max_y + 1, dtype=np.float64) + 0.5
        gx, gy = np.meshgrid(xs, ys)
        w0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / denom
        w1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / denom
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-5) & (w1 >= -1e-5) & (w2 >= -1e-5)
        uv_mask[min_y : max_y + 1, min_x : max_x + 1] |= inside

    uv_texels = int(uv_mask.sum())
    if uv_texels == 0:
        return {"uv_texel_count": 0, "unbaked_uv_texel_ratio": 0.0, "valid_normal_ratio": 0.0}

    baked_mask = pixels_rgba[:, :, 3] > 0.5
    unbaked_count = int((uv_mask & (~baked_mask)).sum())

    decoded = pixels_rgba[:, :, :3] * 2.0 - 1.0
    n_len = np.linalg.norm(decoded, axis=-1)
    valid_mask = uv_mask & baked_mask & (n_len >= 0.7) & (n_len <= 1.3) & (decoded[:, :, 2] > -0.05)
    valid_count = int(valid_mask.sum())

    return {
        "uv_texel_count": uv_texels,
        "unbaked_uv_texel_ratio": round(float(unbaked_count) / float(uv_texels), 6),
        "valid_normal_ratio": round(float(valid_count) / float(uv_texels), 6),
    }


def _udim_axis_tile(value: float, eps: float = 1e-6) -> int:
    """Tile index for one UV axis. The closed far edge (1, 2, ...) stays on that tile."""
    nearest = round(float(value))
    snapped = float(value)
    if nearest >= 1 and abs(float(value) - nearest) <= eps:
        snapped = nearest - eps
    return int(math.floor(snapped))


def write_bake_heatmap(
    target: api.ObjectRef,
    source_objects: Iterable[api.ObjectRef] | None = None,
    output_dir: str = "",
    prefix: str = "bake",
    *,
    uv_layer: str | None = None,
    cage_object: api.ObjectRef | None = None,
    cage_extrusion: float = 0.05,
    max_ray_distance: float = 0.0,
    width: int = 256,
    height: int = 256,
) -> dict[str, Any]:
    """Write a UV heatmap of bake ray hits, misses, and backfaces.

    Green is a front hit, red is a miss, yellow is a backface hit, and black is
    unused UV. Existing cage coverage numbers stay in ``analyze_bake_coverage``.
    """
    import os

    target_obj = api.get_object(target)
    mesh = api._require_mesh(target_obj)
    layer_name = uv_layer if uv_layer is not None else (mesh.uv_layers.active.name if mesh.uv_layers.active else None)
    if layer_name is None or layer_name not in mesh.uv_layers:
        raise ValueError(f"Target mesh {target_obj.name!r} has no UV layer for a bake heatmap")
    w = max(8, int(width))
    h = max(8, int(height))
    pixels = np.zeros((h, w, 3), dtype=np.uint8)
    hits = 0
    misses = 0
    backfaces = 0

    sources = []
    if source_objects:
        sources = [api.get_object(item) for item in source_objects]
    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    t_verts, t_normals, t_tris, _slots, t_tri_normals = _extract_world_triangles(
        target_obj, evaluated=True, depsgraph=depsgraph
    )
    mesh.calc_loop_triangles()
    uv = mesh.uv_layers[layer_name]
    cage_obj = api.get_object(cage_object) if cage_object is not None else None
    c_verts = c_tris = None
    if cage_obj is not None:
        c_verts, _cn, c_tris, _cs, _ctn = _extract_world_triangles(cage_obj, evaluated=True, depsgraph=depsgraph)

    source_bvhs = []
    for src in sources:
        sv, _sn, st, _ss, stn = _extract_world_triangles(src, evaluated=True, depsgraph=depsgraph)
        source_bvhs.append((BVHTree.FromPolygons(sv, st), stn))

    ext_val = float(cage_extrusion)
    ray_limit = float(max_ray_distance) if float(max_ray_distance) > 0.0 else 1e30

    for ti_idx, tri in enumerate(mesh.loop_triangles):
        if ti_idx >= len(t_tris):
            break
        loops = (int(tri.loops[0]), int(tri.loops[1]), int(tri.loops[2]))
        uvs = []
        for loop_index in loops:
            u = float(uv.data[loop_index].uv[0])
            v = float(uv.data[loop_index].uv[1])
            uvs.append((u - _udim_axis_tile(u), v - _udim_axis_tile(v)))
        (u0, v0), (u1, v1), (u2, v2) = uvs
        x0, y0 = u0 * w, v0 * h
        x1, y1 = u1 * w, v1 * h
        x2, y2 = u2 * w, v2 * h
        min_x = max(0, int(math.floor(min(x0, x1, x2))))
        max_x = min(w - 1, int(math.ceil(max(x0, x1, x2))))
        min_y = max(0, int(math.floor(min(y0, y1, y2))))
        max_y = min(h - 1, int(math.ceil(max(y0, y1, y2))))
        if min_x > max_x or min_y > max_y:
            continue
        denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(denom) <= 1e-12:
            continue
        ta, tb, tc = t_tris[ti_idx]
        p0, p1, p2 = t_verts[ta], t_verts[tb], t_verts[tc]
        n0, n1, n2 = t_normals[ta], t_normals[tb], t_normals[tc]
        f_norm = t_tri_normals[ti_idx]
        if c_verts is not None and c_tris is not None and ti_idx < len(c_tris):
            ca, cb, cc = c_tris[ti_idx]
            cp0, cp1, cp2 = c_verts[ca], c_verts[cb], c_verts[cc]
        else:
            cp0 = cp1 = cp2 = None
        for py in range(min_y, max_y + 1):
            gy = py + 0.5
            for px in range(min_x, max_x + 1):
                gx = px + 0.5
                w0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / denom
                w1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / denom
                w2 = 1.0 - w0 - w1
                if w0 < -1e-5 or w1 < -1e-5 or w2 < -1e-5:
                    continue
                color = (40, 180, 70)
                if source_bvhs:
                    pt = p0 * w0 + p1 * w1 + p2 * w2
                    interp_n = n0 * w0 + n1 * w1 + n2 * w2
                    if interp_n.length > 1e-12:
                        interp_n.normalize()
                    elif f_norm.length > 1e-12:
                        interp_n = f_norm
                    else:
                        interp_n = Vector((0.0, 0.0, 1.0))
                    if cp0 is not None:
                        pc = cp0 * w0 + cp1 * w1 + cp2 * w2
                        delta = pt - pc
                        if delta.length > 1e-8:
                            ray_origin = pc
                            ray_dir = delta.normalized()
                        else:
                            ray_origin = pt + interp_n * 1e-5
                            ray_dir = -interp_n
                    else:
                        ray_origin = pt + interp_n * ext_val
                        ray_dir = -interp_n
                    best_dist = None
                    best_normal = None
                    for bvh, stn in source_bvhs:
                        _loc, _nor, hit_idx, hit_dist = bvh.ray_cast(ray_origin, ray_dir, ray_limit)
                        if hit_idx is not None and hit_dist is not None:
                            d_val = float(hit_dist)
                            if best_dist is None or d_val < best_dist:
                                best_dist = d_val
                                best_normal = stn[hit_idx]
                    if best_dist is None:
                        color = (200, 40, 40)
                        misses += 1
                    elif best_normal is not None and ray_dir.dot(best_normal) > 0.0:
                        color = (220, 190, 40)
                        backfaces += 1
                        hits += 1
                    else:
                        hits += 1
                else:
                    hits += 1
                pixels[py, px] = color

    os.makedirs(output_dir or ".", exist_ok=True)
    path = os.path.abspath(os.path.join(output_dir or ".", f"{prefix}_coverage.png"))
    img = blinder.data.images.new("__blinder_bake_heatmap", width=w, height=h, alpha=False, float_buffer=False)
    try:
        img.colorspace_settings.name = "Non-Color"
        rgba = np.ones((h, w, 4), dtype=np.float32)
        rgba[:, :, :3] = pixels.astype(np.float32) / 255.0
        img.pixels.foreach_set(rgba.ravel())
        img.filepath_raw = path
        img.file_format = "PNG"
        img.save()
    finally:
        blinder.data.images.remove(img)
    report_path = os.path.abspath(os.path.join(output_dir or ".", f"{prefix}_coverage.json"))
    payload = {
        "filepath": path,
        "report": report_path,
        "width": w,
        "height": h,
        "hit_count": int(hits),
        "miss_count": int(misses),
        "backface_hit_count": int(backfaces),
        "legend": {"hit": "green", "miss": "red", "backface": "yellow", "unused": "black"},
    }
    with open(report_path, "w", encoding="utf-8") as handle:
        import json

        json.dump(payload, handle)
    payload["bytes"] = os.path.getsize(path)
    return payload


def run_bake_cage(
    target: str,
    *,
    action: str = "generate",
    extrusion: float | None = None,
    material_slots: Sequence[str | int] | None = None,
    per_material_extrusion: dict[str | int, float] | None = None,
    smooth_normals: bool = True,
    clamp_self_intersections: bool = True,
    auto_scale_factor: float = 0.015,
    name: str | None = None,
    source_objects: Sequence[str] | None = None,
    cage_object: str | None = None,
    cage_extrusion: float = 0.05,
    max_ray_distance: float = 0.0,
    source_map: dict[str | int, Sequence[str]] | None = None,
    samples_per_face: int | None = None,
) -> dict[str, Any]:
    """Unified entry point for `blinder_bake_cage` MCP / `bake.cage` RPC tool."""
    act = str(action).strip().lower()
    if act == "generate":
        return generate_bake_cage(
            target,
            extrusion=extrusion,
            material_slots=material_slots,
            per_material_extrusion=per_material_extrusion,
            smooth_normals=smooth_normals,
            clamp_self_intersections=clamp_self_intersections,
            auto_scale_factor=auto_scale_factor,
            name=name,
        )
    if act in ("analyze_coverage", "coverage"):
        return analyze_bake_coverage(
            target,
            source_objects,
            cage_object=cage_object,
            cage_extrusion=cage_extrusion,
            max_ray_distance=max_ray_distance,
            material_slots=material_slots,
            source_map=source_map,
            samples_per_face=samples_per_face,
        )
    raise ValueError(f"action must be 'generate' or 'analyze_coverage', got {action!r}")


__all__ = [
    "analyze_bake_coverage",
    "analyze_normal_map_coverage",
    "generate_bake_cage",
    "resolve_material_slots",
    "resolve_slot_mapping",
    "run_bake_cage",
    "write_bake_heatmap",
]
