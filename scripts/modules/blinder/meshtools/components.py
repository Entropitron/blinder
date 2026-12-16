# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Connected face components and floater classification.

Components are vertex-connected polygon shells. Union-find uses pointer
jumping (path halving) and union by rank. Component volume is
``sculpt.mesh.signed_volume`` on that shell's fan triangles. Area and the
closed flag use the same fan. The largest shell (absolute volume, then face
count, then the lowest id) is main and is never a floater.

A shell is a floater when it is not main and it is small, and either its
axis-aligned box touches or sits inside the main shell (gap 0) or the gap is
greater than ``max_dist_rel`` times the mesh bounding-box diagonal (default
0.02). Small means its face count is at most ``max_faces_frac`` of the mesh
face count (default 0.002), or its absolute volume is at most
``max_volume_frac`` of the main volume (default 0.001). A small shell in the
open gap between those two stays. A large separate part stays.
"""

from __future__ import annotations

import numpy as np

from ..sculpt.mesh import fan_triangles, patch_is_closed, signed_volume, surface_area


def _find(parent: np.ndarray, index: int) -> int:
    """Find with pointer jumping (path halving)."""
    index = int(index)
    while int(parent[index]) != index:
        parent[index] = parent[int(parent[index])]
        index = int(parent[index])
    return index


def _union(parent: np.ndarray, rank: np.ndarray, left: int, right: int) -> None:
    left_root = _find(parent, left)
    right_root = _find(parent, right)
    if left_root == right_root:
        return
    if rank[left_root] < rank[right_root]:
        parent[left_root] = right_root
    elif rank[right_root] < rank[left_root]:
        parent[right_root] = left_root
    else:
        parent[right_root] = left_root
        rank[left_root] = int(rank[left_root]) + 1


def face_component_ids(
    vertex_count: int,
    loop_starts: np.ndarray,
    loop_totals: np.ndarray,
    loop_verts: np.ndarray,
) -> np.ndarray:
    """Return a dense component id per polygon, or -1 when the polygon has no vertices."""
    face_count = int(loop_starts.shape[0])
    ids = np.full(face_count, -1, dtype=np.int32)
    if vertex_count <= 0 or face_count == 0:
        return ids
    parent = np.arange(vertex_count, dtype=np.int32)
    rank = np.zeros(vertex_count, dtype=np.int32)
    starts = loop_starts.tolist()
    totals = loop_totals.tolist()
    verts = loop_verts.tolist()
    for face, (start, total) in enumerate(zip(starts, totals)):
        count = int(total)
        origin = int(start)
        if count < 1 or origin < 0:
            continue
        base = int(verts[origin])
        for offset in range(1, count):
            _union(parent, rank, base, int(verts[origin + offset]))
    roots = np.full(face_count, -1, dtype=np.int32)
    for face, (start, total) in enumerate(zip(starts, totals)):
        if int(total) < 1:
            continue
        roots[face] = _find(parent, int(verts[int(start)]))
    valid = roots[roots >= 0]
    if valid.size == 0:
        return ids
    unique = np.unique(valid)
    remap = {int(root): index for index, root in enumerate(unique.tolist())}
    for face, root in enumerate(roots.tolist()):
        if root >= 0:
            ids[face] = remap[int(root)]
    return ids


def _gap(low_a: np.ndarray, high_a: np.ndarray, low_b: np.ndarray, high_b: np.ndarray) -> float:
    delta = np.maximum(0.0, np.maximum(low_a - high_b, low_b - high_a))
    return float(np.linalg.norm(delta))


def _shell_arrays(loop_starts, loop_totals, loop_verts, faces: np.ndarray):
    starts: list[int] = []
    totals: list[int] = []
    verts: list[int] = []
    cursor = 0
    for face in faces.tolist():
        start = int(loop_starts[face])
        total = int(loop_totals[face])
        if total < 3:
            continue
        starts.append(cursor)
        totals.append(total)
        verts.extend(int(loop_verts[start + offset]) for offset in range(total))
        cursor += total
    if not starts:
        empty_i = np.zeros(0, dtype=np.int32)
        return empty_i, empty_i, empty_i
    return (
        np.asarray(starts, dtype=np.int32),
        np.asarray(totals, dtype=np.int32),
        np.asarray(verts, dtype=np.int32),
    )


def parts_report(
    positions: np.ndarray,
    loop_starts: np.ndarray,
    loop_totals: np.ndarray,
    loop_verts: np.ndarray,
    *,
    total_faces: int,
    bbox_diagonal: float,
    max_faces_frac: float = 0.002,
    max_volume_frac: float = 0.001,
    max_dist_rel: float = 0.02,
) -> dict:
    """Classify shells. ``positions`` are the coordinates ``signed_volume`` should use."""
    component_ids = face_component_ids(len(positions), loop_starts, loop_totals, loop_verts)
    if component_ids.size == 0 or not bool(np.any(component_ids >= 0)):
        return {"count": 0, "main": None, "items": [], "floater_faces": 0}
    count = int(component_ids.max()) + 1
    items: list[dict] = []
    boxes: list[tuple[np.ndarray, np.ndarray]] = []
    for component in range(count):
        faces = np.nonzero(component_ids == component)[0].astype(np.int32)
        shell_starts, shell_totals, shell_verts = _shell_arrays(loop_starts, loop_totals, loop_verts, faces)
        triangles = fan_triangles(shell_starts, shell_totals, shell_verts)
        if shell_verts.size:
            used = np.unique(shell_verts)
            points = positions[used]
            low = points.min(axis=0)
            high = points.max(axis=0)
        else:
            low = np.zeros(3, dtype=np.float64)
            high = np.zeros(3, dtype=np.float64)
        items.append(
            {
                "id": component,
                "faces": int(faces.size),
                "volume_m3": float(signed_volume(positions, triangles)),
                "area_m2": float(surface_area(positions, triangles)),
                "closed": bool(patch_is_closed(triangles)),
                "is_floater": False,
                "gap_to_main_m": 0.0,
            }
        )
        boxes.append((low, high))
    main = max(items, key=lambda item: (abs(item["volume_m3"]), item["faces"], -item["id"]))
    main_id = int(main["id"])
    main_low, main_high = boxes[main_id]
    main_volume = abs(float(main["volume_m3"]))
    face_limit = float(max_faces_frac) * float(total_faces)
    volume_limit = float(max_volume_frac) * main_volume
    separation = float(max_dist_rel) * float(bbox_diagonal)
    floater_faces = 0
    for item, (low, high) in zip(items, boxes):
        if item["id"] == main_id:
            item["gap_to_main_m"] = 0.0
            item["is_floater"] = False
            continue
        gap = _gap(low, high, main_low, main_high)
        item["gap_to_main_m"] = gap
        small = item["faces"] <= face_limit or abs(item["volume_m3"]) <= volume_limit
        # gap 0 is touching or enclosed. Those tiny shells are floaters.
        # A positive gap at or under the separation is a nearby small part.
        item["is_floater"] = bool(small and (gap <= 0.0 or gap > separation))
        if item["is_floater"]:
            floater_faces += int(item["faces"])
    return {
        "count": count,
        "main": main_id,
        "items": items,
        "floater_faces": int(floater_faces),
    }
