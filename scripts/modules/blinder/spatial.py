# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exact 3D spatial reasoning, BVH collision/grounding checks, raycasting, and placement for AI agents."""

from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

import bmesh
import blinder
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import api

_AXIS_INDEX = {"X": 0, "Y": 1, "Z": 2}


def _build_world_mesh_bvh(
    obj: blinder.types.Object,
    depsgraph: blinder.types.Depsgraph,
    *,
    evaluated: bool = True,
) -> dict[str, Any] | None:
    """Build a triangulated world-space BVHTree and tight vertex AABB for a mesh object."""
    if obj.type != "MESH" or obj.data is None:
        return None
    obj_eval = obj.evaluated_get(depsgraph) if evaluated else obj
    world_mat = obj_eval.matrix_world.copy()

    eval_mesh = None
    bm = bmesh.new()
    try:
        if evaluated:
            eval_mesh = obj_eval.to_mesh()
            mesh_src = eval_mesh
        else:
            mesh_src = obj.data

        bm.from_mesh(mesh_src)
        if len(bm.verts) == 0:
            return None

        bmesh.ops.transform(bm, matrix=world_mat, verts=bm.verts)
        if len(bm.faces) > 0:
            bmesh.ops.triangulate(bm, faces=bm.faces)
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

        min_v = Vector((float("inf"), float("inf"), float("inf")))
        max_v = Vector((float("-inf"), float("-inf"), float("-inf")))
        verts: list[Vector] = []
        for v in bm.verts:
            co = v.co.copy()
            verts.append(co)
            if co.x < min_v.x:
                min_v.x = co.x
            if co.y < min_v.y:
                min_v.y = co.y
            if co.z < min_v.z:
                min_v.z = co.z
            if co.x > max_v.x:
                max_v.x = co.x
            if co.y > max_v.y:
                max_v.y = co.y
            if co.z > max_v.z:
                max_v.z = co.z

        bvh = BVHTree.FromBMesh(bm) if len(bm.faces) > 0 else None
        face_centers = [f.calc_center_median().copy() for f in bm.faces]
        closed, closed_reason = _mesh_closed_reason(bm)
        samples = [co.copy() for co in verts]
        for edge in bm.edges:
            samples.append(((edge.verts[0].co + edge.verts[1].co) * 0.5).copy())
        return {
            "object": obj,
            "name": obj.name,
            "bvh": bvh,
            "min": min_v,
            "max": max_v,
            "center": (min_v + max_v) * 0.5,
            "dimensions": max_v - min_v,
            "verts": verts,
            "samples": samples,
            "face_centers": face_centers,
            "closed": closed,
            "closed_reason": closed_reason,
        }
    finally:
        bm.free()
        if eval_mesh is not None:
            obj_eval.to_mesh_clear()


def _mesh_closed_reason(bm: bmesh.types.BMesh) -> tuple[bool, str | None]:
    if len(bm.faces) == 0:
        return False, "mesh has no faces"
    for edge in bm.edges:
        linked = len(edge.link_faces)
        if linked == 2:
            continue
        if linked < 2:
            return False, "open mesh"
        return False, "non-manifold mesh"
    return True, None


_INSIDE_RAYS = (
    Vector((1.0, 0.017, 0.009)),
    Vector((0.013, 1.0, 0.019)),
    Vector((0.023, 0.011, 1.0)),
)


def _point_inside_closed(bvh: BVHTree, point: Vector) -> bool:
    """Odd ray crossings against the actual triangles. Concave pockets stay outside."""
    nearest = bvh.find_nearest(point)
    if nearest[0] is not None and nearest[3] is not None and nearest[3] <= 1.0e-6:
        return False
    votes = 0
    for direction in _INSIDE_RAYS:
        direction = direction.normalized()
        origin = point.copy()
        hits = 0
        for _step in range(128):
            hit = bvh.ray_cast(origin, direction, 1.0e6)
            if hit[0] is None:
                break
            hits += 1
            origin = hit[0] + direction * 1.0e-5
        if hits % 2 == 1:
            votes += 1
    return votes >= 2


def _aabb_contains(outer: dict[str, Any], inner: dict[str, Any], eps: float) -> bool:
    return (
        inner["min"].x >= outer["min"].x - eps
        and inner["min"].y >= outer["min"].y - eps
        and inner["min"].z >= outer["min"].z - eps
        and inner["max"].x <= outer["max"].x + eps
        and inner["max"].y <= outer["max"].y + eps
        and inner["max"].z <= outer["max"].z + eps
    )


def _samples_inside(inner: dict[str, Any], outer: dict[str, Any]) -> bool:
    if not inner["verts"]:
        return False
    return all(_point_inside_closed(outer["bvh"], point) for point in inner["verts"])


def _contained_object(a: dict[str, Any], b: dict[str, Any], eps: float) -> str | None:
    if not a["closed"] or not b["closed"]:
        return None
    if _aabb_contains(b, a, eps) and _samples_inside(a, b):
        return a["name"]
    if _aabb_contains(a, b, eps) and _samples_inside(b, a):
        return b["name"]
    return None


def _penetration_depth(a: dict[str, Any], b: dict[str, Any]) -> tuple[float | None, str | None]:
    if not a["closed"] or not b["closed"]:
        reasons = []
        if not a["closed"]:
            reasons.append(f"{a['name']}: {a['closed_reason']}")
        if not b["closed"]:
            reasons.append(f"{b['name']}: {b['closed_reason']}")
        return None, "; ".join(reasons)
    deepest = 0.0
    found = False
    for src, dst in ((a, b), (b, a)):
        for point in src["samples"]:
            if not _point_inside_closed(dst["bvh"], point):
                continue
            nearest = dst["bvh"].find_nearest(point)
            if nearest[0] is None or nearest[3] is None:
                return None, "penetration depth could not be measured"
            found = True
            if nearest[3] > deepest:
                deepest = float(nearest[3])
    if not found:
        return None, "penetration depth could not be measured"
    return round(deepest, 6), None


def _detect_surface_touch(
    a: dict[str, Any],
    b: dict[str, Any],
    eps: float,
) -> tuple[int, Vector] | None:
    """Detect coplanar/flush contact within `eps` when strict triangle-triangle overlap is empty."""
    ov_min_x = max(a["min"].x, b["min"].x) - eps
    ov_min_y = max(a["min"].y, b["min"].y) - eps
    ov_min_z = max(a["min"].z, b["min"].z) - eps
    ov_max_x = min(a["max"].x, b["max"].x) + eps
    ov_max_y = min(a["max"].y, b["max"].y) + eps
    ov_max_z = min(a["max"].z, b["max"].z) + eps

    contacts: list[Vector] = []
    for src, dst_bvh in ((a, b["bvh"]), (b, a["bvh"])):
        checked = 0
        for pt in (*src["verts"], *src["face_centers"]):
            if (
                ov_min_x <= pt.x <= ov_max_x
                and ov_min_y <= pt.y <= ov_max_y
                and ov_min_z <= pt.z <= ov_max_z
            ):
                loc, _normal, _idx, _dist = dst_bvh.find_nearest(pt, eps)
                if loc is not None:
                    contacts.append((pt + loc) * 0.5)
                    if len(contacts) >= 64:
                        break
                checked += 1
                if checked >= 512:
                    break
        if len(contacts) >= 64:
            break

    if not contacts:
        return None
    acc = Vector((0.0, 0.0, 0.0))
    for c in contacts:
        acc += c
    return len(contacts), acc / float(len(contacts))


def _bounds_dict(min_v: Vector, max_v: Vector) -> dict[str, list[float]]:
    center = (min_v + max_v) * 0.5
    dims = max_v - min_v
    return {
        "min": [round(float(min_v.x), 6), round(float(min_v.y), 6), round(float(min_v.z), 6)],
        "max": [round(float(max_v.x), 6), round(float(max_v.y), 6), round(float(max_v.z), 6)],
        "center": [round(float(center.x), 6), round(float(center.y), 6), round(float(center.z), 6)],
        "dimensions": [round(float(dims.x), 6), round(float(dims.y), 6), round(float(dims.z), 6)],
    }


def _resolve_mesh_targets(
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None,
) -> list[blinder.types.Object]:
    if targets is None:
        return [o for o in api.list_objects() if o.type == "MESH" and o.data is not None]
    resolved = api._resolve_objects(targets)
    if not resolved:
        raise ValueError("targets must not be empty; pass targets=None to query all scene meshes")
    meshes = [o for o in resolved if o.type == "MESH" and o.data is not None]
    meshes.sort(key=lambda o: o.name)
    return meshes


def _is_ancestor(a: blinder.types.Object, b: blinder.types.Object) -> bool:
    cur = a.parent
    while cur is not None:
        if cur == b:
            return True
        cur = cur.parent
    return False


def _translate_world(obj: blinder.types.Object, delta_world: Vector) -> None:
    """Shift `obj` by a world-space translation delta, accounting for any parent transform."""
    if obj.parent is None:
        obj.location = obj.location + delta_world
    else:
        api.sync()
        mat = obj.matrix_world.copy()
        mat.translation = mat.translation + delta_world
        obj.matrix_world = mat


def _mesh_min_distance(a: dict[str, Any], b: dict[str, Any]) -> float:
    """Compute surface-to-surface minimum distance between two separated meshes via their BVHTrees."""
    best = float("inf")
    for src, dst_bvh in ((a, b["bvh"]), (b, a["bvh"])):
        if dst_bvh is None:
            continue
        pts = (*src["verts"], *src["face_centers"])
        step = max(1, len(pts) // 4096)
        for pt in pts[::step]:
            loc, _normal, _idx, dist = dst_bvh.find_nearest(pt, best)
            if loc is not None and dist < best:
                best = float(dist)
                if best <= 1e-9:
                    return 0.0
    if not math.isfinite(best):
        dx = max(0.0, max(a["min"].x - b["max"].x, b["min"].x - a["max"].x))
        dy = max(0.0, max(a["min"].y - b["max"].y, b["min"].y - a["max"].y))
        dz = max(0.0, max(a["min"].z - b["max"].z, b["min"].z - a["max"].z))
        return math.sqrt(dx * dx + dy * dy + dz * dz)
    return best


def _canonical_pair(name_a: str, name_b: str) -> tuple[str, str]:
    return (name_a, name_b) if name_a <= name_b else (name_b, name_a)


def _parse_socket_pairs(
    socket_pairs: Sequence[Sequence[str]] | None,
) -> dict[tuple[str, str], tuple[str, str]]:
    declared: dict[tuple[str, str], tuple[str, str]] = {}
    if socket_pairs is None:
        return declared
    if isinstance(socket_pairs, (str, bytes)) or not isinstance(socket_pairs, Sequence):
        raise ValueError("'socket_pairs' must be a sequence of [host, part] name pairs")
    for index, pair in enumerate(socket_pairs):
        if isinstance(pair, (str, bytes)) or not isinstance(pair, Sequence) or len(pair) != 2:
            raise ValueError(f"socket_pairs[{index}] must be a 2-element [object_a, object_b] sequence")
        a_name, b_name = pair[0], pair[1]
        if not isinstance(a_name, str) or not a_name.strip() or not isinstance(b_name, str) or not b_name.strip():
            raise ValueError(f"socket_pairs[{index}] object names must be non-empty strings")
        if a_name == b_name:
            raise ValueError(f"socket_pairs[{index}] object names must be distinct, got {a_name!r}")
        key = _canonical_pair(a_name, b_name)
        declared.setdefault(key, (a_name, b_name))
    return declared


def _build_contact_report(
    declared_sockets: dict[tuple[str, str], tuple[str, str]],
    intersections: Sequence[dict[str, Any]],
    socketed: Sequence[dict[str, Any]],
    detached_sockets: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """Separate host-insert seating from insert-insert crossings and other intersections.

    Declared socket pairs stay out of ``intersections``. Two declared inserts that
    penetrate each other stay in ``intersections`` and are also listed here, with
    the host each insert belongs to.
    """
    insert_hosts: dict[str, list[str]] = {}
    for host, insert in declared_sockets.values():
        hosts = insert_hosts.setdefault(insert, [])
        if host not in hosts:
            hosts.append(host)

    seating: list[dict[str, Any]] = []
    for rec in socketed:
        key = _canonical_pair(rec["object_a"], rec["object_b"])
        host, insert = declared_sockets[key]
        kind = rec.get("contact_kind") or "intersecting"
        status = "touching" if kind == "touching" else "seated"
        seating.append(
            {
                "host": host,
                "insert": insert,
                "status": status,
                "overlap_depth": rec["min_overlap_depth"],
                "overlapping_triangle_pairs": rec["overlapping_triangle_pairs"],
                "contact_center": list(rec["contact_center"]),
                "min_distance": 0.0,
                "contact_kind": kind,
            }
        )
    for rec in detached_sockets:
        seating.append(
            {
                "host": rec["object_a"],
                "insert": rec["object_b"],
                "status": "detached",
                "overlap_depth": 0.0,
                "overlapping_triangle_pairs": 0,
                "contact_center": None,
                "min_distance": rec["min_distance"],
                "contact_kind": None,
            }
        )
    seating.sort(key=lambda item: (item["host"], item["insert"], item["status"]))

    insert_names = set(insert_hosts)
    crossings: list[dict[str, Any]] = []
    unclassified: list[dict[str, Any]] = []
    for rec in intersections:
        name_a = rec["object_a"]
        name_b = rec["object_b"]
        if name_a in insert_names and name_b in insert_names:
            hosts_a = list(insert_hosts[name_a])
            hosts_b = list(insert_hosts[name_b])
            shared = [host for host in hosts_a if host in set(hosts_b)]
            enriched = dict(rec)
            enriched["hosts"] = {name_a: hosts_a, name_b: hosts_b}
            enriched["shared_hosts"] = shared
            enriched["shared_host"] = shared[0] if len(shared) == 1 else None
            crossings.append(enriched)
        else:
            unclassified.append(dict(rec))
    crossings.sort(key=lambda item: (item["object_a"], item["object_b"]))
    unclassified.sort(key=lambda item: (item["object_a"], item["object_b"]))

    return {
        "host_insert_seating": seating,
        "insert_crossings": crossings,
        "unclassified_intersections": unclassified,
        "summary": {
            "host_insert_seating": len(seating),
            "seated": sum(1 for item in seating if item["status"] == "seated"),
            "touching": sum(1 for item in seating if item["status"] == "touching"),
            "detached": sum(1 for item in seating if item["status"] == "detached"),
            "insert_crossings": len(crossings),
            "unclassified_intersections": len(unclassified),
        },
    }


def check_intersections(
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    *,
    evaluated: bool = True,
    ignore_parent_child: bool = False,
    touch_epsilon: float = 1e-4,
    include_touching: bool = False,
    socket_pairs: Sequence[Sequence[str]] | None = None,
    respect_socket_metadata: bool = True,
    include_socketed: bool = False,
    include_contact_report: bool = False,
) -> dict[str, Any]:
    """Detect exact BVH mesh-vs-mesh intersections (distinguishing flush contact from penetration).

    ``min_overlap_depth`` and ``min_aabb_overlap`` are the smallest bounding-box
    overlap. ``penetration_depth`` is the deepest closed-mesh penetration, or
    null with ``penetration_depth_reason`` when a mesh is open or the depth
    cannot be measured. A closed mesh fully inside another is reported as
    ``contained``.

    Declared host/insert sockets (``socket_pairs`` or a ``blinder_socket_parent``
    property) are reported as seating, not as intersections. When any socket is
    declared, or when ``include_contact_report`` is true, the result also
    includes ``contact_report`` with ``host_insert_seating``, ``insert_crossings``,
    and ``unclassified_intersections``. Insert-insert penetrations stay in
    ``intersections`` and are repeated under ``contact_report["insert_crossings"]``.
    """
    if not isinstance(touch_epsilon, (int, float)) or isinstance(touch_epsilon, bool) or touch_epsilon < 0:
        raise ValueError("'touch_epsilon' must be a non-negative number")
    if not isinstance(respect_socket_metadata, bool):
        raise ValueError("'respect_socket_metadata' must be a boolean")
    if not isinstance(include_socketed, bool):
        raise ValueError("'include_socketed' must be a boolean")
    if not isinstance(include_contact_report, bool):
        raise ValueError("'include_contact_report' must be a boolean")
    eps = float(touch_epsilon)
    declared_sockets = _parse_socket_pairs(socket_pairs)

    objs = _resolve_mesh_targets(targets)
    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()

    entries: list[dict[str, Any]] = []
    entries_by_name: dict[str, dict[str, Any]] = {}
    for obj in objs:
        info = _build_world_mesh_bvh(obj, depsgraph, evaluated=evaluated)
        if info is not None and info["bvh"] is not None:
            entries.append(info)
            entries_by_name[info["name"]] = info

    if respect_socket_metadata:
        for info in entries:
            parent_prop = info["object"].get("blinder_socket_parent")
            if isinstance(parent_prop, str) and parent_prop.strip() and parent_prop != info["name"]:
                key = _canonical_pair(parent_prop, info["name"])
                declared_sockets.setdefault(key, (parent_prop, info["name"]))

    intersections: list[dict[str, Any]] = []
    touching: list[dict[str, Any]] = []
    socketed: list[dict[str, Any]] = []
    matched_socket_keys: set[tuple[str, str]] = set()

    n = len(entries)
    for i in range(n):
        a = entries[i]
        for j in range(i + 1, n):
            b = entries[j]
            pair_key = _canonical_pair(a["name"], b["name"])
            is_socket = pair_key in declared_sockets
            if (
                not is_socket
                and ignore_parent_child
                and (_is_ancestor(a["object"], b["object"]) or _is_ancestor(b["object"], a["object"]))
            ):
                continue

            # Broadphase AABB overlap check.
            ox = min(a["max"].x, b["max"].x) - max(a["min"].x, b["min"].x)
            oy = min(a["max"].y, b["max"].y) - max(a["min"].y, b["min"].y)
            oz = min(a["max"].z, b["max"].z) - max(a["min"].z, b["min"].z)
            if ox < -eps or oy < -eps or oz < -eps:
                continue

            min_axis_overlap = min(ox, oy, oz)
            strict_pairs = a["bvh"].overlap(b["bvh"])
            contained_name = None
            if strict_pairs:
                classification = "touching" if min_axis_overlap <= eps else "intersecting"
                acc = Vector((0.0, 0.0, 0.0))
                sample_count = min(len(strict_pairs), 256)
                for idx_a, idx_b in strict_pairs[:sample_count]:
                    acc += (a["face_centers"][idx_a] + b["face_centers"][idx_b]) * 0.5
                contact_center = acc / float(sample_count)
                pair_count = len(strict_pairs)
            else:
                contained_name = _contained_object(a, b, eps)
                if contained_name is not None:
                    classification = "contained"
                    pair_count = 0
                    inner = a if contained_name == a["name"] else b
                    contact_center = inner["center"]
                elif eps > 0.0:
                    touch_hit = _detect_surface_touch(a, b, eps)
                    if touch_hit is None:
                        continue
                    classification = "touching"
                    pair_count, contact_center = touch_hit
                else:
                    continue

            aabb_depth = round(max(min_axis_overlap, 0.0), 6)
            if classification == "touching":
                if a["closed"] and b["closed"]:
                    penetration_depth, penetration_reason = 0.0, None
                else:
                    penetration_depth, penetration_reason = _penetration_depth(a, b)
                    if penetration_depth is None:
                        penetration_reason = penetration_reason or "open mesh"
            else:
                penetration_depth, penetration_reason = _penetration_depth(a, b)
            record: dict[str, Any] = {
                "object_a": a["name"],
                "object_b": b["name"],
                "classification": "socketed" if is_socket else classification,
                "overlapping_triangle_pairs": pair_count,
                "aabb_overlap_size": [round(max(ox, 0.0), 6), round(max(oy, 0.0), 6), round(max(oz, 0.0), 6)],
                "min_aabb_overlap": aabb_depth,
                "min_overlap_depth": aabb_depth,
                "penetration_depth": penetration_depth,
                "penetration_depth_reason": penetration_reason,
                "contained": contained_name is not None,
                "contained_object": contained_name,
                "contact_center": [
                    round(float(contact_center.x), 6),
                    round(float(contact_center.y), 6),
                    round(float(contact_center.z), 6),
                ],
            }
            if is_socket:
                record["contact_kind"] = classification
                socketed.append(record)
                matched_socket_keys.add(pair_key)
            elif classification == "touching":
                touching.append(record)
            else:
                intersections.append(record)

    detached_sockets: list[dict[str, Any]] = []
    for pair_key, (orig_a, orig_b) in declared_sockets.items():
        if pair_key in matched_socket_keys:
            continue
        info_a = entries_by_name.get(orig_a)
        info_b = entries_by_name.get(orig_b)
        if info_a is None or info_b is None:
            continue
        detached_sockets.append(
            {
                "object_a": orig_a,
                "object_b": orig_b,
                "min_distance": round(_mesh_min_distance(info_a, info_b), 6),
            }
        )

    result: dict[str, Any] = {
        "checked_objects": [e["name"] for e in entries],
        "has_intersections": len(intersections) > 0,
        "intersection_count": len(intersections),
        "touching_count": len(touching),
        "intersections": intersections,
    }
    if include_touching:
        result["touching"] = touching
    if include_socketed or socket_pairs is not None or declared_sockets:
        result["socketed_count"] = len(socketed)
        result["detached_socket_count"] = len(detached_sockets)
        result["socketed"] = socketed
        result["detached_sockets"] = detached_sockets
    if include_contact_report or include_socketed or socket_pairs is not None or declared_sockets:
        result["contact_report"] = _build_contact_report(
            declared_sockets,
            intersections,
            socketed,
            detached_sockets,
        )
    return result


def _sample_bottom_xy_points(min_v: Vector, max_v: Vector) -> list[tuple[float, float]]:
    cx = (min_v.x + max_v.x) * 0.5
    cy = (min_v.y + max_v.y) * 0.5
    dx = (max_v.x - min_v.x) * 0.35
    dy = (max_v.y - min_v.y) * 0.35
    pts = [(cx, cy)]
    if dx > 1e-6 or dy > 1e-6:
        pts.extend(
            [
                (cx - dx, cy - dy),
                (cx + dx, cy - dy),
                (cx - dx, cy + dy),
                (cx + dx, cy + dy),
            ]
        )
    return pts


def check_grounding(
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    *,
    ground_z: float = 0.0,
    tolerance: float = 1e-3,
    evaluated: bool = True,
) -> dict[str, Any]:
    """Classify each mesh object as 'grounded', 'supported', 'floating', or 'sinking'."""
    if not isinstance(tolerance, (int, float)) or isinstance(tolerance, bool) or tolerance < 0:
        raise ValueError("'tolerance' must be a non-negative number")
    tol = float(tolerance)
    gz = float(ground_z)

    target_objs = _resolve_mesh_targets(targets)
    all_scene_meshes = [o for o in api.list_objects() if o.type == "MESH" and o.data is not None]

    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()

    bvh_by_name: dict[str, dict[str, Any]] = {}
    for obj in all_scene_meshes:
        info = _build_world_mesh_bvh(obj, depsgraph, evaluated=evaluated)
        if info is not None:
            bvh_by_name[obj.name] = info

    objects_report: list[dict[str, Any]] = []
    counts = {"grounded": 0, "supported": 0, "floating": 0, "sinking": 0}
    down = Vector((0.0, 0.0, -1.0))

    for obj in target_objs:
        info = bvh_by_name.get(obj.name)
        if info is None:
            continue
        min_z = float(info["min"].z)
        gap_ground = min_z - gz

        # Probe for any supporting mesh directly beneath this object's footprint.
        best_support: dict[str, Any] | None = None
        sample_pts = _sample_bottom_xy_points(info["min"], info["max"])
        ray_start_z = min_z + tol + 1e-4

        for other_name, other in bvh_by_name.items():
            if other_name == obj.name or other["bvh"] is None:
                continue
            # XY broadphase + must extend below or near our bottom.
            if (
                other["max"].x < info["min"].x - tol
                or other["min"].x > info["max"].x + tol
                or other["max"].y < info["min"].y - tol
                or other["min"].y > info["max"].y + tol
                or other["min"].z > min_z + tol
            ):
                continue

            for sx, sy in sample_pts:
                origin = Vector((sx, sy, ray_start_z))
                hit_loc, _norm, _idx, dist = other["bvh"].ray_cast(origin, down)
                if hit_loc is not None:
                    support_gap = min_z - float(hit_loc.z)
                    if support_gap >= -tol:
                        if best_support is None or support_gap < best_support["gap_z"]:
                            best_support = {
                                "object": other_name,
                                "surface_z": round(float(hit_loc.z), 6),
                                "gap_z": round(float(support_gap), 6),
                            }

        if gap_ground < -tol:
            status = "sinking"
        elif abs(gap_ground) <= tol:
            status = "grounded"
        elif best_support is not None and abs(best_support["gap_z"]) <= tol:
            status = "supported"
        else:
            status = "floating"

        counts[status] += 1
        entry: dict[str, Any] = {
            "object": obj.name,
            "status": status,
            "min_z": round(min_z, 6),
            "gap_to_ground": round(gap_ground, 6),
            "bounds_world": _bounds_dict(info["min"], info["max"]),
        }
        if status == "supported" and best_support is not None:
            entry["supported_by"] = best_support["object"]
            entry["support_surface_z"] = best_support["surface_z"]
            entry["support_gap_z"] = best_support["gap_z"]
        elif best_support is not None:
            entry["nearest_support"] = best_support
        objects_report.append(entry)

    return {
        "ground_z": gz,
        "tolerance": tol,
        "summary": counts,
        "all_grounded_or_supported": (counts["floating"] == 0 and counts["sinking"] == 0),
        "objects": objects_report,
    }


def snap_to_ground(
    targets: api.ObjectRef | Iterable[api.ObjectRef],
    *,
    ground_z: float = 0.0,
    evaluated: bool = True,
) -> list[dict[str, Any]]:
    """Translate each mesh object vertically so its tight world-space `min_z` rests exactly at `ground_z`."""
    objs = _resolve_mesh_targets(targets)
    gz = float(ground_z)
    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()

    results: list[dict[str, Any]] = []
    for obj in objs:
        info = _build_world_mesh_bvh(obj, depsgraph, evaluated=evaluated)
        if info is None:
            raise ValueError(f"Mesh {obj.name!r} has no vertices")
        prev_min_z = float(info["min"].z)
        delta_z = gz - prev_min_z
        _translate_world(obj, Vector((0.0, 0.0, delta_z)))
        results.append(
            {
                "object": obj.name,
                "prev_min_z": round(prev_min_z, 6),
                "new_min_z": round(gz, 6),
                "delta_z": round(delta_z, 6),
            }
        )
    api.sync()
    return results


def place_on_top(
    target: api.ObjectRef,
    support: api.ObjectRef,
    *,
    offset: float = 0.0,
    align_xy: str | None = None,
    evaluated: bool = True,
) -> dict[str, Any]:
    """Place `target` flush on top of `support` using exact raycast + tight world-space bounds."""
    if align_xy is not None and align_xy not in ("center",):
        raise ValueError(f"align_xy must be None or 'center', got {align_xy!r}")

    target_obj = api.get_object(target)
    support_obj = api.get_object(support)
    if target_obj == support_obj:
        raise ValueError("target and support must be distinct objects")

    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    t_info = _build_world_mesh_bvh(target_obj, depsgraph, evaluated=evaluated)
    s_info = _build_world_mesh_bvh(support_obj, depsgraph, evaluated=evaluated)
    if t_info is None:
        raise ValueError(f"Target {target_obj.name!r} is not a non-empty mesh")
    if s_info is None:
        raise ValueError(f"Support {support_obj.name!r} is not a non-empty mesh")

    dx = 0.0
    dy = 0.0
    if align_xy == "center":
        dx = float(s_info["center"].x - t_info["center"].x)
        dy = float(s_info["center"].y - t_info["center"].y)

    # Probe exact support top Z under target's resulting XY footprint via downward raycasts.
    shifted_min = t_info["min"] + Vector((dx, dy, 0.0))
    shifted_max = t_info["max"] + Vector((dx, dy, 0.0))
    sample_pts = _sample_bottom_xy_points(shifted_min, shifted_max)
    ray_origin_z = float(s_info["max"].z) + 1.0
    down = Vector((0.0, 0.0, -1.0))

    hit_zs: list[float] = []
    if s_info["bvh"] is not None:
        for sx, sy in sample_pts:
            hit_loc, _norm, _idx, _dist = s_info["bvh"].ray_cast(Vector((sx, sy, ray_origin_z)), down)
            if hit_loc is not None:
                hit_zs.append(float(hit_loc.z))

    # Use highest surface hit underneath footprint so target never clips into raised features;
    # fall back to support's tight AABB max_z if target XY does not overlap support.
    support_z = max(hit_zs) if hit_zs else float(s_info["max"].z)
    dz = (support_z + float(offset)) - float(t_info["min"].z)

    delta = Vector((dx, dy, dz))
    _translate_world(target_obj, delta)
    api.sync()

    updated = _build_world_mesh_bvh(target_obj, blinder.context.evaluated_depsgraph_get(), evaluated=evaluated)
    return {
        "target": target_obj.name,
        "support": support_obj.name,
        "support_surface_z": round(support_z, 6),
        "used_raycast": len(hit_zs) > 0,
        "delta": [round(dx, 6), round(dy, 6), round(dz, 6)],
        "new_bounds_world": _bounds_dict(updated["min"], updated["max"]) if updated else None,
    }


def align_objects(
    targets: Sequence[api.ObjectRef],
    *,
    axis: str = "X",
    mode: str = "CENTER",
    reference: api.ObjectRef | None = None,
    evaluated: bool = True,
) -> list[dict[str, Any]]:
    """Align or evenly distribute mesh objects along `axis` ('X'|'Y'|'Z') by tight world bounds."""
    axis_key = str(axis).upper()
    if axis_key not in _AXIS_INDEX:
        raise ValueError(f"axis must be 'X', 'Y', or 'Z', got {axis!r}")
    mode_key = str(mode).upper()
    if mode_key not in ("MIN", "CENTER", "MAX", "DISTRIBUTE"):
        raise ValueError(f"mode must be 'MIN', 'CENTER', 'MAX', or 'DISTRIBUTE', got {mode!r}")

    ax = _AXIS_INDEX[axis_key]
    objs = api._resolve_objects(targets)
    if len(objs) < 2 and reference is None:
        raise ValueError("align_objects requires at least 2 targets (or 1 target with a reference)")

    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    infos: list[dict[str, Any]] = []
    for obj in objs:
        info = _build_world_mesh_bvh(obj, depsgraph, evaluated=evaluated)
        if info is None:
            raise ValueError(f"Object {obj.name!r} is not a non-empty mesh")
        infos.append(info)

    def _coord(info: dict[str, Any], key: str) -> float:
        if key == "MIN":
            return float(info["min"][ax])
        if key == "MAX":
            return float(info["max"][ax])
        return float(info["center"][ax])

    deltas: list[dict[str, Any]] = []
    if mode_key == "DISTRIBUTE":
        if len(infos) < 3:
            raise ValueError("DISTRIBUTE mode requires at least 3 targets")
        ordered = sorted(infos, key=lambda it: float(it["center"][ax]))
        start_c = float(ordered[0]["center"][ax])
        end_c = float(ordered[-1]["center"][ax])
        step = (end_c - start_c) / float(len(ordered) - 1)
        for idx, info in enumerate(ordered):
            target_c = start_c + step * idx
            shift = target_c - float(info["center"][ax])
            if abs(shift) > 1e-9:
                vec = Vector((0.0, 0.0, 0.0))
                vec[ax] = shift
                _translate_world(info["object"], vec)
            deltas.append({"object": info["name"], "axis": axis_key, "delta": round(shift, 6)})
    else:
        if reference is not None:
            ref_obj = api.get_object(reference)
            ref_info = _build_world_mesh_bvh(ref_obj, depsgraph, evaluated=evaluated)
            if ref_info is None:
                raise ValueError(f"Reference {ref_obj.name!r} is not a non-empty mesh")
            ref_val = _coord(ref_info, mode_key)
        else:
            ref_val = _coord(infos[0], mode_key)

        for info in infos:
            shift = ref_val - _coord(info, mode_key)
            if abs(shift) > 1e-9:
                vec = Vector((0.0, 0.0, 0.0))
                vec[ax] = shift
                _translate_world(info["object"], vec)
            deltas.append({"object": info["name"], "axis": axis_key, "delta": round(shift, 6)})

    api.sync()
    return deltas


def raycast(
    origin: Sequence[float],
    direction: Sequence[float],
    *,
    max_distance: float = 1000.0,
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    evaluated: bool = True,
) -> dict[str, Any]:
    """Cast a world-space ray against scene meshes (or `targets`) using evaluated BVH trees."""
    orig = Vector((float(origin[0]), float(origin[1]), float(origin[2])))
    dir_raw = Vector((float(direction[0]), float(direction[1]), float(direction[2])))
    if dir_raw.length < 1e-12:
        raise ValueError("Ray direction must be a non-zero vector")
    dir_norm = dir_raw.normalized()
    max_dist = float(max_distance)
    if not math.isfinite(max_dist) or max_dist <= 0.0:
        raise ValueError("'max_distance' must be a finite positive number")

    objs = _resolve_mesh_targets(targets)
    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()

    best: dict[str, Any] | None = None
    best_dist = max_dist

    for obj in objs:
        info = _build_world_mesh_bvh(obj, depsgraph, evaluated=evaluated)
        if info is None or info["bvh"] is None:
            continue
        loc, norm, face_idx, dist = info["bvh"].ray_cast(orig, dir_norm, best_dist)
        if loc is not None and dist <= best_dist:
            best_dist = float(dist)
            best = {
                "hit": True,
                "object": obj.name,
                "location": [round(float(loc.x), 6), round(float(loc.y), 6), round(float(loc.z), 6)],
                "normal": [round(float(norm.x), 6), round(float(norm.y), 6), round(float(norm.z), 6)],
                "distance": round(float(dist), 6),
                "face_index": int(face_idx),
            }

    if best is None:
        return {
            "hit": False,
            "object": None,
            "location": None,
            "normal": None,
            "distance": None,
            "face_index": None,
        }
    return best


__all__ = [
    "align_objects",
    "check_grounding",
    "check_intersections",
    "place_on_top",
    "raycast",
    "snap_to_ground",
]
