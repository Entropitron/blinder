# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sumner and Popovic deformation transfer in pure NumPy.

Each triangle gets a fourth vertex along its normal. The deformation gradient
maps that frame from the warped source neutral to a warped source pose. Target
vertices are solved so their edges follow the transferred gradients. Neck and
back-of-head anchors stay pinned, and one sparse system is reused for every
shape key.
"""

from __future__ import annotations

import json

import numpy as np

from . import correspondence, landmarks as landmark_table, math_core, model, registry

PROP = "blinder_gnm_retarget"
_NOISE = 1e-6
_LAMBDA = 1e-4


def retarget(
    target_object: str,
    landmarks: dict | str,
    source_object: str | None = None,
    source_landmarks: dict | str | None = None,
    model: str | None = None,
    variant: str | None = None,
    shapes: list | None = None,
    seam_masks: dict | None = None,
    jaw_bone: bool = False,
    jaw_max_angle_deg: float = 35.0,
    creature_bones: bool = False,
) -> dict:
    """Retarget source blendshapes onto ``target_object`` and author shape keys."""
    import blinder

    if not isinstance(target_object, str) or not target_object:
        raise ValueError("target_object must be a nonempty string")
    if landmarks != "auto" and (not isinstance(landmarks, dict) or not landmarks):
        raise ValueError("landmarks must be a nonempty object or \"auto\"")
    if not isinstance(jaw_bone, bool):
        raise TypeError("jaw_bone must be a boolean")
    if not isinstance(creature_bones, bool):
        raise TypeError("creature_bones must be a boolean")
    angle = float(jaw_max_angle_deg)
    if not np.isfinite(angle) or angle <= 0.0:
        raise ValueError("jaw_max_angle_deg must be a positive number")
    target = blinder.data.objects.get(target_object)
    if target is None or target.type != "MESH":
        raise ValueError(f"target mesh {target_object!r} was not found")

    source = _load_source(source_object, model, variant, shapes)
    if source.get("missing"):
        return source["missing"]

    target_vertices, target_polygons, target_groups = _mesh_arrays(target)
    detected_target = None
    if landmarks == "auto":
        from . import autolandmark

        detected_target = autolandmark.detect(target_vertices, target_polygons)
        landmarks = detected_target["landmarks"]
        if not seam_masks:
            seam_masks = detected_target["seam_masks"]
    target_marks = landmark_table.landmark_positions(target_vertices, landmarks)
    if source_landmarks in (None, "auto") and source["vertices"].shape[0] != landmark_table.GNM_VERTEX_COUNT:
        from . import autolandmark

        source_landmarks = autolandmark.detect(source["vertices"], source["polygons"])["landmarks"]
    source_marks = _source_landmarks(source, source_landmarks)
    target_triangles = correspondence.triangulate(target_polygons)
    source_triangles = correspondence.triangulate(source["polygons"])

    masks = seam_masks if isinstance(seam_masks, dict) else {}
    source_labels = landmark_table.seam_labels(
        source["vertices"].shape[0],
        masks.get("source") if isinstance(masks.get("source"), dict) else masks,
        vertices=source["vertices"],
        groups=source["groups"],
        landmarks=source_marks,
    )
    target_labels = landmark_table.seam_labels(
        target_vertices.shape[0],
        masks.get("target") if isinstance(masks.get("target"), dict) else masks,
        vertices=target_vertices,
        groups=target_groups,
        landmarks=target_marks,
    )

    warped, aligned = correspondence.align_source(
        source["vertices"],
        source_marks,
        target_vertices,
        target_marks,
        source_labels=source_labels,
        target_labels=target_labels,
        source_triangles=source_triangles,
    )
    icp_offset = warped - correspondence.apply_tps(aligned["warp"], source["vertices"])
    warp_state = {
        "warp": aligned["warp"],
        "source_neutral": correspondence.apply_tps(aligned["warp"], source["vertices"]),
        "icp_offset": icp_offset,
    }
    source_classes = landmark_table.triangle_classes(source_triangles, source_labels)
    target_classes = landmark_table.triangle_classes(target_triangles, target_labels)
    mapping = correspondence.match_triangles(
        target_vertices,
        target_triangles,
        warped,
        source_triangles,
        target_classes,
        source_classes,
    )
    anchors = _anchors(target_vertices, target_marks, target_triangles)
    system = build_system(target_vertices, target_triangles, anchors)
    authored = []
    solved = {"Basis": target_vertices}
    for name, posed in source["shapes"].items():
        posed_warp = correspondence.apply_warp(warp_state, posed)
        gradients = deformation_gradients(warped, posed_warp, source_triangles)
        transferred = gradients[mapping]
        coords = solve_pose(system, target_vertices, target_triangles, transferred)
        delta = coords - target_vertices
        delta[np.linalg.norm(delta, axis=1) < _NOISE] = 0.0
        coords = target_vertices + delta
        solved[name] = coords
        authored.append(name)
    _write_shape_keys(target, solved)
    state = {
        "version": 1,
        "source_object": source_object or "",
        "model": source.get("model", ""),
        "shapes": authored,
        "anchors": anchors.astype(int).tolist(),
        "jaw_bone": bool(jaw_bone),
        "jaw_max_angle_deg": angle,
        "landmarks": {name: target_marks[name].tolist() for name in target_marks},
        "landmark_rms": aligned["report"]["landmark_rms"],
    }
    target[PROP] = json.dumps(state)
    if jaw_bone:
        from . import hybrid_jaw

        hybrid_jaw.apply_hybrid_jaw(
            target,
            landmarks,
            masks.get("target") if isinstance(masks.get("target"), dict) else masks,
            angle,
        )
    if creature_bones:
        from . import creature

        creature.apply_creature_bones(target, landmarks if isinstance(landmarks, dict) else target_marks)
    return {
        "ok": True,
        "name": target.name,
        "shapes": authored,
        "vertices": int(target_vertices.shape[0]),
        "anchors": int(anchors.size),
        "landmark_rms": state["landmark_rms"],
        "jaw_bone": bool(jaw_bone),
        "jaw_max_angle_deg": angle,
        "creature_bones": bool(creature_bones),
        "landmarks_auto": detected_target is not None,
    }


def deformation_gradients(neutral: np.ndarray, posed: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Per-triangle 3x3 gradients ``S = V_posed @ inv(V_neutral)``."""
    frames_n = _frames(neutral, triangles)
    frames_p = _frames(posed, triangles)
    gradients = np.empty((triangles.shape[0], 3, 3), dtype=np.float64)
    for index in range(triangles.shape[0]):
        try:
            inverse = np.linalg.inv(frames_n[index])
        except np.linalg.LinAlgError:
            inverse = np.linalg.pinv(frames_n[index])
        gradients[index] = frames_p[index] @ inverse
    return gradients


def build_system(vertices: np.ndarray, triangles: np.ndarray, anchors: np.ndarray) -> dict:
    """Assemble the pinned edge system once. Coordinates share this matrix."""
    count = vertices.shape[0]
    pinned = np.zeros(count, dtype=bool)
    pinned[np.asarray(anchors, dtype=np.int64)] = True
    free = np.flatnonzero(~pinned)
    if free.size == 0:
        raise ValueError("retarget pinned every vertex")
    free_index = np.full(count, -1, dtype=np.int32)
    free_index[free] = np.arange(free.size, dtype=np.int32)
    rows_i: list[int] = []
    cols: list[int] = []
    data: list[float] = []
    edges: list[tuple[int, int]] = []
    row = 0
    for tri in np.asarray(triangles, dtype=np.int32):
        for start, end in ((tri[0], tri[1]), (tri[0], tri[2])):
            edges.append((int(start), int(end)))
            for vertex, coeff in ((int(end), 1.0), (int(start), -1.0)):
                column = int(free_index[vertex])
                if column >= 0:
                    rows_i.append(row)
                    cols.append(column)
                    data.append(coeff)
            row += 1
    matrix = _csr(np.asarray(rows_i), np.asarray(cols), np.asarray(data), (row, free.size))
    diagonal = np.full(free.size, _LAMBDA, dtype=np.float64)
    for column, value in zip(cols, data):
        diagonal[column] += value * value
    return {
        "matrix": matrix,
        "edges": edges,
        "free": free,
        "pinned": pinned,
        "diagonal": diagonal,
        "rest": np.asarray(vertices, dtype=np.float64),
    }


def solve_pose(system: dict, rest: np.ndarray, triangles: np.ndarray, gradients: np.ndarray) -> np.ndarray:
    """Solve ``(A^T A + lambda I) X = A^T B`` for an (N, 3) pose."""
    rhs_edges = np.empty((len(system["edges"]), 3), dtype=np.float64)
    rest = np.asarray(rest, dtype=np.float64)
    for row, ((start, end), tri_index) in enumerate(zip(system["edges"], _edge_triangles(triangles))):
        edge = rest[end] - rest[start]
        rhs_edges[row] = gradients[tri_index] @ edge
    # Move pinned contributions onto the right-hand side.
    free = system["free"]
    pinned = system["pinned"]
    adjusted = rhs_edges.copy()
    for row, (start, end) in enumerate(system["edges"]):
        if pinned[end]:
            adjusted[row] -= rest[end]
        if pinned[start]:
            adjusted[row] += rest[start]
    matrix = system["matrix"]
    rhs = _csr_t_matvec(matrix, adjusted)
    guess = rest[free]
    solved = _cg(matrix, rhs, guess, system["diagonal"])
    coords = rest.copy()
    coords[free] = solved
    return coords


def _edge_triangles(triangles: np.ndarray) -> list[int]:
    order = []
    for index in range(triangles.shape[0]):
        order.append(index)
        order.append(index)
    return order


def _frames(vertices: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    verts = np.asarray(vertices, dtype=np.float64)
    frames = np.empty((triangles.shape[0], 3, 3), dtype=np.float64)
    for index, (i, j, k) in enumerate(np.asarray(triangles, dtype=np.int32)):
        edge1 = verts[j] - verts[i]
        edge2 = verts[k] - verts[i]
        normal = np.cross(edge1, edge2)
        length = float(np.linalg.norm(normal))
        if length < 1e-12:
            normal = np.array([0.0, 0.0, 1.0])
        else:
            normal = normal / np.sqrt(length)
        frames[index] = np.column_stack((edge1, edge2, normal))
    return frames


def _anchors(vertices: np.ndarray, marks: dict[str, np.ndarray], triangles: np.ndarray | None = None) -> np.ndarray:
    points = np.stack(list(marks.values()))
    center = points.mean(axis=0)
    radius = float(np.max(np.linalg.norm(points - center, axis=1)))
    hinge_names = [name for name in ("jaw_hinge_left", "jaw_hinge_right") if name in marks]
    root = np.mean([marks[name] for name in hinge_names], axis=0) if hinge_names else center
    forward = marks.get("nose_tip", center) - root
    if float(np.linalg.norm(forward)) < 1e-8:
        forward = marks.get("nose_tip", center) - center
    if float(np.linalg.norm(forward)) < 1e-8:
        forward = np.array([0.0, -1.0, 0.0])
    forward = forward / np.linalg.norm(forward)
    # Pin the neck and the back of the head. The chin stays free so the jaw can drop.
    depth = (vertices - root) @ forward
    face_depth = float(np.min((points - root) @ forward))
    chosen = np.flatnonzero(depth < face_depth - 0.35 * radius)
    if chosen.size < 3:
        chosen = np.argsort(depth)[: max(3, vertices.shape[0] // 20)]
    chin = marks.get("chin")
    if chin is not None and chosen.size:
        keep = np.linalg.norm(vertices[chosen] - chin, axis=1) > 0.25 * radius
        if np.count_nonzero(keep) >= 3:
            chosen = chosen[keep]
    chosen = np.unique(chosen.astype(np.int64))
    if triangles is None:
        return chosen
    # Edge constraints fix shape and rotation, not translation. Pin one vertex
    # on any connected component the back-of-head anchors missed.
    parent = np.arange(vertices.shape[0])

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = int(parent[index])
        return index

    for a, b, c in np.asarray(triangles, dtype=np.int32):
        for u, v in ((a, b), (b, c), (c, a)):
            ru, rv = find(int(u)), find(int(v))
            if ru != rv:
                parent[rv] = ru
    pinned = set(int(item) for item in chosen)
    roots = {}
    for index in range(vertices.shape[0]):
        roots.setdefault(find(index), []).append(index)
    depth = (vertices - root) @ forward
    extra = []
    for members in roots.values():
        if any(member in pinned for member in members):
            continue
        extra.append(min(members, key=lambda member: depth[member]))
    if extra:
        chosen = np.unique(np.concatenate([chosen, np.asarray(extra, dtype=np.int64)]))
    return chosen


def _csr(rows, cols, data, shape):
    order = np.lexsort((cols, rows))
    rows = rows[order]
    cols = cols[order]
    data = data[order].astype(np.float64)
    indptr = np.zeros(shape[0] + 1, dtype=np.int32)
    if rows.size:
        np.add.at(indptr, rows + 1, 1)
    np.cumsum(indptr, out=indptr)
    return {"indptr": indptr, "indices": cols.astype(np.int32), "data": data, "shape": shape}


def _csr_matvec(matrix, values):
    values = np.asarray(values, dtype=np.float64)
    counts = np.diff(matrix["indptr"])
    rows = np.repeat(np.arange(matrix["shape"][0]), counts)
    gathered = values[matrix["indices"]]
    weighted = matrix["data"][:, None] * gathered if values.ndim == 2 else matrix["data"] * gathered
    out = np.zeros((matrix["shape"][0],) + values.shape[1:], dtype=np.float64)
    if rows.size:
        np.add.at(out, rows, weighted)
    return out


def _csr_t_matvec(matrix, values):
    values = np.asarray(values, dtype=np.float64)
    counts = np.diff(matrix["indptr"])
    rows = np.repeat(np.arange(matrix["shape"][0]), counts)
    weighted = matrix["data"][:, None] * values[rows] if values.ndim == 2 else matrix["data"] * values[rows]
    out = np.zeros((matrix["shape"][1],) + values.shape[1:], dtype=np.float64)
    if rows.size:
        np.add.at(out, matrix["indices"], weighted)
    return out


def _normal_matvec(matrix, values, diagonal):
    # ``diagonal`` is the Jacobi preconditioner. The operator itself only adds lambda I.
    del diagonal
    return _csr_t_matvec(matrix, _csr_matvec(matrix, values)) + _LAMBDA * values


def _cg(matrix, rhs, guess, diagonal, iterations: int = 400, tolerance: float = 1e-8) -> np.ndarray:
    x = np.array(guess, dtype=np.float64, copy=True)
    r = rhs - _normal_matvec(matrix, x, diagonal)
    z = r / diagonal[:, None]
    p = z.copy()
    rz = float(np.sum(r * z))
    if rz == 0.0:
        return x
    for _ in range(iterations):
        ap = _normal_matvec(matrix, p, diagonal)
        denom = float(np.sum(p * ap))
        if abs(denom) < 1e-30:
            break
        alpha = rz / denom
        x = x + alpha * p
        r = r - alpha * ap
        if float(np.sqrt(np.sum(r * r))) < tolerance:
            break
        z = r / diagonal[:, None]
        rz_next = float(np.sum(r * z))
        p = z + (rz_next / rz) * p
        rz = rz_next
    return x


def _load_source(source_object, model_path, variant, shapes) -> dict:
    if source_object:
        import blinder

        obj = blinder.data.objects.get(source_object)
        if obj is None or obj.type != "MESH":
            raise ValueError(f"source mesh {source_object!r} was not found")
        vertices, polygons, groups = _mesh_arrays(obj, basis=True)
        shape_map = _object_shapes(obj, shapes)
        return {
            "vertices": vertices,
            "polygons": polygons,
            "groups": groups,
            "shapes": shape_map,
            "model": "",
            "object": obj,
        }
    try:
        path = registry.resolve_model(model_path, variant)
        head = model.load_model(path)
    except registry.MissingWeights as exc:
        return {"missing": registry.dependency_report(str(exc))}
    vertices = math_core.to_blender(head.template_vertices)
    polygons = [tuple(int(v) for v in quad) for quad in head.quads]
    groups = {
        name: np.flatnonzero(head.groups[index] > 0.5)
        for index, name in enumerate(head.group_names)
    }
    names = list(head.expression_names)
    if shapes:
        wanted = [str(item) for item in shapes]
        missing = [name for name in wanted if name not in names]
        if missing:
            raise ValueError(f"source archive has no shapes {missing}")
        names = wanted
    shape_map = {}
    for name in names:
        index = head.expression_names.index(name)
        posed = head.template_vertices + head.expression_basis[index]
        shape_map[name] = math_core.to_blender(posed)
    return {
        "vertices": vertices,
        "polygons": polygons,
        "groups": groups,
        "shapes": shape_map,
        "model": str(path),
    }


def _source_landmarks(source: dict, source_landmarks: dict | None) -> dict[str, np.ndarray]:
    if source_landmarks:
        return landmark_table.landmark_positions(source["vertices"], source_landmarks)
    obj = source.get("object")
    if obj is not None and "blinder_gnm_landmarks" in obj:
        raw = obj["blinder_gnm_landmarks"]
        stored = json.loads(raw) if isinstance(raw, str) else raw
        return landmark_table.landmark_positions(source["vertices"], stored)
    if source["vertices"].shape[0] == landmark_table.GNM_VERTEX_COUNT:
        return landmark_table.landmark_positions(
            source["vertices"], landmark_table.gnm_landmark_indices(source["vertices"].shape[0])
        )
    groups = source["groups"]
    found = {}
    for name in landmark_table.LANDMARK_NAMES:
        if name in groups and len(groups[name]):
            found[name] = source["vertices"][int(groups[name][0])]
    if len(found) >= 4:
        return found
    raise ValueError("source landmarks are required unless the source is a GNM head")


def _mesh_arrays(obj, basis: bool = False):
    mesh = obj.data
    if basis and mesh.shape_keys is not None and "Basis" in mesh.shape_keys.key_blocks:
        coords = mesh.shape_keys.key_blocks["Basis"]
        vertices = np.array([item.co[:] for item in coords.data], dtype=np.float64)
    else:
        vertices = np.array([vertex.co[:] for vertex in mesh.vertices], dtype=np.float64)
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    homo = np.concatenate([vertices, np.ones((vertices.shape[0], 1))], axis=1)
    vertices = (homo @ matrix.T)[:, :3]
    polygons = [tuple(poly.vertices) for poly in mesh.polygons]
    groups = {}
    for group in obj.vertex_groups:
        ids = [vertex.index for vertex in mesh.vertices if any(item.group == group.index for item in vertex.groups)]
        groups[group.name] = np.asarray(ids, dtype=np.int64)
    return vertices, polygons, groups


def _object_shapes(obj, shapes) -> dict[str, np.ndarray]:
    keys = obj.data.shape_keys
    if keys is None or len(keys.key_blocks) < 2:
        raise ValueError(f"source mesh {obj.name!r} has no shape keys")
    basis = np.array([item.co[:] for item in keys.key_blocks["Basis"].data], dtype=np.float64)
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    available = [block.name for block in keys.key_blocks if block.name != "Basis"]
    names = available if not shapes else [str(item) for item in shapes]
    missing = [name for name in names if name not in available]
    if missing:
        raise ValueError(f"source mesh has no shapes {missing}")
    result = {}
    for name in names:
        local = np.array([item.co[:] for item in keys.key_blocks[name].data], dtype=np.float64)
        homo = np.concatenate([local, np.ones((local.shape[0], 1))], axis=1)
        result[name] = (homo @ matrix.T)[:, :3]
    if not result:
        raise ValueError("no shapes selected")
    # basis is read so a missing Basis fails loudly above
    _ = basis
    return result


def _write_shape_keys(obj, solved: dict[str, np.ndarray]) -> None:
    import blinder

    if obj.data.shape_keys is not None:
        obj.shape_key_clear()
    inverse = np.array(obj.matrix_world.inverted(), dtype=np.float64)
    basis = obj.shape_key_add(name="Basis", from_mix=False)
    _assign_key(basis, solved["Basis"], inverse)
    for name, coords in solved.items():
        if name == "Basis":
            continue
        key = obj.shape_key_add(name=name, from_mix=False)
        key.relative_key = basis
        _assign_key(key, coords, inverse)
    obj.data.update()


def _assign_key(key, world: np.ndarray, inverse: np.ndarray) -> None:
    homo = np.concatenate([world, np.ones((world.shape[0], 1))], axis=1)
    local = (homo @ inverse.T)[:, :3]
    flat = np.ascontiguousarray(local, dtype=np.float32).reshape(-1)
    key.data.foreach_set("co", flat)
