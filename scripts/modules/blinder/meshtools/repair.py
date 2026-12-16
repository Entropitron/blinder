# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``blinder_mesh_repair`` core: weld, degenerates, floaters, non-manifold, holes, normals.

Edits go through ``bmesh`` on a copy of the mesh. Weld is ``bmesh.ops.remove_doubles``,
degenerates are ``bmesh.ops.dissolve_degenerate`` plus a zero-area face delete, normals
are ``bmesh.ops.recalc_face_normals``, and flat holes are ``bmesh.ops.holes_fill``. Shells
come from ``meshtools.components`` (union-find, floater rule) and boundary loops from
``meshtools.holes``. Nothing here re-implements those two kernels.

Harmonic fill builds concentric rings inside a boundary loop (ring ``k`` has about
``n (m-k) / m`` vertices, ``m = round(n / pi)``, one centre vertex), then solves
``L^p x = 0`` on the new vertices with matrix-free conjugate gradient in numpy.
``L = D - A`` is the combinatorial graph Laplacian of the patch. The boundary loop and
one ring of existing neighbours outside it are fixed, so order 2 continues the
surface smoothly. ``harmonic_order`` is 1 (membrane) or 2 (thin plate, default).

Positions are object-space. Floater and weld thresholds are relative to the object-space
bounding-box diagonal. Writing rebuilds the mesh from the bmesh, which keeps the attributes
bmesh carries, but connectivity-changing steps do not transfer data this unit does not know.

Guards: non-finite input is refused; a fill vertex that the solve moves more than
``guards.max_displacement_m`` from its ring seed, or a solve that does not converge or is not
finite, keeps the flat seed for that hole (``flat_fallback``); and if the final mesh has more
non-manifold edges than the input, or any non-finite coordinate, nothing is written
(``aborted``). T8 owns decimate, fix_self_intersections, and denoise.
"""

from __future__ import annotations

import hashlib
import math
import time

import numpy as np

from .components import face_component_ids, parts_report
from .holes import _boundary_edges, _walk_loops, hole_report

DESCRIPTION = (
    "Repair a mesh in place: weld (merge by distance), remove_degenerate, remove_floaters, "
    "fix_non_manifold, fill_holes, fix_normals, with presets ai_generated and scan. "
    "Floaters are small separated shells (blinder_mesh_stats parts rule); the main shell is never removed. "
    "fill_holes method flat or harmonic (matrix-free conjugate gradient, harmonic_order 1 or 2, default 2). "
    "max_edges / max_perimeter / max_perimeter_rel choose which holes fill; keep_open lists hole indices "
    "(ids from blinder_mesh_stats holes), {hole: i}, or {near: [x,y,z], radius_m} that stay open. "
    "weld merge_dist defaults to 1e-6 of the bounding-box diagonal. "
    "Presets: ai_generated = weld, remove_degenerate, remove_floaters, fix_non_manifold, fill_holes(max_edges 16, harmonic), "
    "fix_normals. scan = weld, remove_floaters, fix_non_manifold, fill_holes(harmonic), fix_normals. minimal = weld, "
    "remove_degenerate, fix_normals. Denoise, decimate, fix_self_intersections, remove_internal and the other "
    "ops and presets are later (INVALID_PARAM; preset steps that are later are skipped with a warning). "
    "dry_run runs the plan on a copy and writes nothing: committed false, no undo step. "
    "checkpoint defaults to true when not a dry_run (undo name at most 63 UTF-8 bytes, repair:<request_id> or repair). "
    "guards.max_displacement_m: a harmonic fill vertex moved farther than this from its flat seed keeps the seed. "
    "Built-in guards: non-finite coordinates refuse the call; more non-manifold edges or non-finite output than the input "
    "writes nothing. Connectivity changes rebuild the mesh from bmesh; UV and attributes are not transferred by this unit. "
    "Device is cpu. Errors are {ok: false, error: {code, message, path, details}}."
)

_TOP_KEYS = ("object", "preset", "pipeline", "guards", "dry_run", "checkpoint", "request_id", "seed")

_IMPLEMENTED = ("weld", "remove_degenerate", "remove_floaters", "fix_non_manifold", "fill_holes", "fix_normals")
_LATER_OPS = (
    "remove_internal",
    "fix_self_intersections",
    "denoise",
    "decimate",
    "voxel_remesh",
    "quad_remesh",
    "close_shell",
    "recenter",
    "triangulate",
    "quadify",
)
_PRESETS = {
    "ai_generated": (
        {"op": "weld"},
        {"op": "remove_degenerate"},
        {"op": "remove_floaters", "mode": "small"},
        {"op": "fix_non_manifold", "strategy": "auto"},
        {"op": "fill_holes", "max_edges": 16, "method": "harmonic"},
        {"op": "fix_normals", "method": "orient_outward"},
    ),
    "scan": (
        {"op": "weld"},
        {"op": "remove_floaters", "mode": "small"},
        {"op": "fix_non_manifold", "strategy": "auto"},
        {"op": "fill_holes", "method": "harmonic"},
        {"op": "fix_normals", "method": "orient_outward"},
    ),
    "minimal": (
        {"op": "weld"},
        {"op": "remove_degenerate"},
        {"op": "fix_normals", "method": "orient_outward"},
    ),
}
_PRESET_LATER = {
    "ai_generated": ["remove_internal", "denoise", "decimate"],
    "scan": ["fix_self_intersections", "denoise", "decimate"],
    "minimal": [],
}
_LATER_PRESETS = ("auto", "cad_import", "game_ready", "print_ready")


class RepairError(Exception):
    def __init__(self, code: str, message: str, path: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path
        self.details = details or {}

    def as_dict(self, request_id=None) -> dict:
        return {
            "ok": False,
            "request_id": request_id,
            "committed": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "path": self.path,
                "details": self.details,
            },
        }


def _hash_positions(positions: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(positions, dtype=np.float64).tobytes()).hexdigest()


# ---------------------------------------------------------------------------
# Pure numpy fill kernel
# ---------------------------------------------------------------------------


def _strip(outer: list[int], inner: list[int]) -> list[tuple[int, int, int]]:
    """Triangles between two closed rings in the same rotational direction.

    Both rings are parametrised by fraction of turn. Triangles are counter-clockwise
    when ``outer`` is counter-clockwise with the inside on its left.
    """
    na, nb = len(outer), len(inner)
    tris: list[tuple[int, int, int]] = []
    i = j = 0
    while i < na or (nb > 1 and j < nb):
        advance_a = j >= nb or (i < na and (i + 1) * nb <= (j + 1) * na)
        if nb == 1:
            advance_a = True
        if advance_a:
            tris.append((outer[i % na], outer[(i + 1) % na], inner[j % nb]))
            i += 1
        else:
            tris.append((inner[(j + 1) % nb], inner[j % nb], outer[i % na]))
            j += 1
    return tris


def ring_fill(loop_positions: np.ndarray) -> tuple[np.ndarray, list[tuple[int, int, int]], int]:
    """Seed a hole with concentric rings.

    Returns ``(new_positions, triangles, ring_count)``. Triangle indices ``0..n-1`` are the
    boundary loop in the given order, ``n..`` index ``new_positions``. The triangles wind in
    the direction of the loop order. A 3-loop is a single triangle with no new vertices.
    """
    count = int(loop_positions.shape[0])
    if count < 3:
        return np.zeros((0, 3)), [], 0
    if count == 3:
        return np.zeros((0, 3)), [(0, 1, 2)], 0
    centre = loop_positions.mean(axis=0)
    # Two rings per boundary edge-length of radius. One (n / 2pi) leaves a
    # 28-edge hole on a unit sphere 1.4e-3 off the surface; n / pi stays under 1e-3.
    rings = max(1, int(round(count / math.pi)))
    new_positions: list[np.ndarray] = []
    layers: list[list[int]] = [list(range(count))]
    for level in range(1, rings):
        size = int(round(count * (rings - level) / rings))
        if size < 3:
            break
        scale = 1.0 - level / rings
        ids = []
        for slot in range(size):
            source = int(round(slot * count / size)) % count
            new_positions.append(centre + scale * (loop_positions[source] - centre))
            ids.append(count + len(new_positions) - 1)
        layers.append(ids)
    new_positions.append(centre.copy())
    layers.append([count + len(new_positions) - 1])
    triangles: list[tuple[int, int, int]] = []
    for outer, inner in zip(layers[:-1], layers[1:]):
        triangles.extend(_strip(outer, inner))
    return np.asarray(new_positions, dtype=np.float64).reshape(-1, 3), triangles, rings


def _laplacian(values: np.ndarray, edges: np.ndarray, degree: np.ndarray, weights: np.ndarray) -> np.ndarray:
    out = degree[:, None] * values
    np.subtract.at(out, edges[:, 0], weights[:, None] * values[edges[:, 1]])
    np.subtract.at(out, edges[:, 1], weights[:, None] * values[edges[:, 0]])
    return out


def _cg_pass(result, edges, free, order, weights, tolerance, max_iterations):
    size = result.shape[0]
    degree = np.zeros(size)
    np.add.at(degree, edges[:, 0], weights)
    np.add.at(degree, edges[:, 1], weights)

    def apply(vector_free: np.ndarray) -> np.ndarray:
        full = np.zeros((size, 1), dtype=np.float64)
        full[free, 0] = vector_free
        for _ in range(order):
            full = _laplacian(full, edges, degree, weights)
        return full[free, 0]

    fixed = result.copy()
    fixed[free] = 0.0
    rhs = fixed
    for _ in range(order):
        rhs = _laplacian(rhs, edges, degree, weights)
    rhs = -rhs[free]
    x = result[free].copy()
    converged = True
    total = 0
    for axis in range(3):
        b = rhs[:, axis]
        unknown = x[:, axis].copy()
        residual = b - apply(unknown)
        direction = residual.copy()
        rr = float(residual @ residual)
        scale = max(float(b @ b), 1e-300)
        iterations = 0
        while rr > (tolerance ** 2) * scale and iterations < max_iterations:
            ap = apply(direction)
            denom = float(direction @ ap)
            if denom <= 0.0 or not math.isfinite(denom):
                break
            alpha = rr / denom
            unknown += alpha * direction
            residual -= alpha * ap
            new_rr = float(residual @ residual)
            direction = residual + (new_rr / rr) * direction
            rr = new_rr
            iterations += 1
        total += iterations
        if rr > (1e-6 ** 2) * scale and rr > 1e-24:
            converged = False
        x[:, axis] = unknown
    result[free] = x
    return converged, total


def solve_fill(
    positions: np.ndarray,
    edges: np.ndarray,
    free: np.ndarray,
    order: int = 2,
    *,
    tolerance: float = 1e-10,
    max_iterations: int = 2000,
    reweights: int = 2,
) -> tuple[np.ndarray, bool, int]:
    """Solve ``L^order x = 0`` on ``free`` vertices, all others fixed. Matrix-free CG.

    ``positions`` is ``(N, 3)`` with the seed on ``free`` rows. ``edges`` is ``(E, 2)``
    patch edges and must hold every edge incident to a free vertex and, for order 2, to
    each of their neighbours. ``L`` has edge weights ``1 / length``, recomputed from the
    current positions on each of ``reweights`` passes. Returns ``(positions, converged,
    cg_iterations)``.
    """
    result = np.array(positions, dtype=np.float64, copy=True)
    free = np.asarray(free, dtype=np.int64)
    if free.size == 0 or edges.size == 0:
        return result, True, 0
    converged = True
    total = 0
    for _ in range(max(1, int(reweights))):
        lengths = np.linalg.norm(result[edges[:, 0]] - result[edges[:, 1]], axis=1)
        weights = 1.0 / np.maximum(lengths, 1e-12 * max(float(lengths.max()), 1e-300))
        done, used = _cg_pass(result, edges, free, order, weights, tolerance, max_iterations)
        converged = converged and done
        total += used
    return result, converged, total


# ---------------------------------------------------------------------------
# bmesh adapter
# ---------------------------------------------------------------------------


def _arrays(bm):
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    bm.faces.ensure_lookup_table()
    positions = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64).reshape(-1, 3)
    starts, totals, verts = [], [], []
    cursor = 0
    for face in bm.faces:
        ids = [v.index for v in face.verts]
        starts.append(cursor)
        totals.append(len(ids))
        verts.extend(ids)
        cursor += len(ids)
    return (
        positions,
        np.asarray(starts, dtype=np.int32),
        np.asarray(totals, dtype=np.int32),
        np.asarray(verts, dtype=np.int32),
    )


def _diagonal(positions: np.ndarray) -> float:
    if positions.shape[0] == 0:
        return 0.0
    return float(np.linalg.norm(positions.max(axis=0) - positions.min(axis=0)))


def _counts(bm) -> dict:
    nm = sum(1 for edge in bm.edges if len(edge.link_faces) > 2)
    boundary = sum(1 for edge in bm.edges if len(edge.link_faces) == 1)
    return {
        "verts": len(bm.verts),
        "edges": len(bm.edges),
        "faces": len(bm.faces),
        "non_manifold_edges": nm,
        "boundary_edges": boundary,
    }


def _finite(bm) -> bool:
    return all(math.isfinite(c) for v in bm.verts for c in v.co)


def _drop_orphans(bm, candidates) -> int:
    import bmesh

    orphans = [v for v in candidates if v.is_valid and not v.link_faces]
    if orphans:
        bmesh.ops.delete(bm, geom=orphans, context="VERTS")
    return len(orphans)


def _positive(value, path: str, default=None, *, allow_zero: bool = True):
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise RepairError("INVALID_PARAM", f"{path} must be a finite number.", path, {})
    if value < 0 or (value == 0 and not allow_zero):
        raise RepairError("INVALID_PARAM", f"{path} must be {'>=' if allow_zero else '>'} 0.", path, {})
    return float(value)


def _step_keys(spec: dict, allowed: tuple, path: str) -> None:
    bad = sorted(set(spec) - set(allowed) - {"op"})
    if bad:
        raise RepairError(
            "INVALID_PARAM",
            f"Unknown key {bad[0]!r} for op {spec['op']!r}. Valid keys: {list(allowed)}.",
            f"{path}.{bad[0]}",
            {"valid_keys": list(allowed)},
        )


def _step_weld(bm, spec, path, ctx):
    import bmesh

    positions, *_ = _arrays(bm)
    dist = _positive(spec.get("merge_dist"), f"{path}.merge_dist", 1e-6 * _diagonal(positions))
    before = len(bm.verts)
    if dist > 0.0 and bm.verts:
        bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=dist)
    removed = before - len(bm.verts)
    return {"verts_removed": removed, "merge_dist": dist}, {}


def _step_degenerate(bm, spec, path, ctx):
    import bmesh

    positions, *_ = _arrays(bm)
    diag = _diagonal(positions)
    area_rel = _positive(spec.get("min_area_rel"), f"{path}.min_area_rel", 1e-12)
    faces_before = len(bm.faces)
    verts_before = len(bm.verts)
    touched = [v for v in bm.verts if v.link_faces]
    if bm.edges:
        bmesh.ops.dissolve_degenerate(bm, edges=list(bm.edges), dist=max(1e-9 * diag, 1e-12))
    flat = [f for f in bm.faces if f.calc_area() <= area_rel * diag * diag]
    if flat:
        bmesh.ops.delete(bm, geom=flat, context="FACES_ONLY")
    _drop_orphans(bm, touched)
    return {
        "faces_removed": faces_before - len(bm.faces),
        "verts_removed": verts_before - len(bm.verts),
    }, {}


def _step_floaters(bm, spec, path, ctx):
    import bmesh

    mode = spec.get("mode", "small")
    if mode not in ("small", "keep_largest"):
        raise RepairError(
            "INVALID_PARAM",
            f"remove_floaters mode {mode!r} is later. Use small or keep_largest.",
            f"{path}.mode",
            {"valid": ["small", "keep_largest"], "later": ["keep_n", "not_touching_main"]},
        )
    positions, starts, totals, verts = _arrays(bm)
    if not len(bm.faces):
        return {"floaters_removed": 0, "faces_removed": 0}, {}
    diag = _diagonal(positions)
    report = parts_report(
        positions,
        starts,
        totals,
        verts,
        total_faces=len(bm.faces),
        bbox_diagonal=diag,
        max_faces_frac=_positive(spec.get("max_faces_frac"), f"{path}.max_faces_frac", 0.002),
        max_volume_frac=_positive(spec.get("max_volume_frac"), f"{path}.max_volume_frac", 0.001),
        max_dist_rel=_positive(spec.get("max_gap_rel"), f"{path}.max_gap_rel", 0.02),
    )
    if report["count"] < 2:
        return {"floaters_removed": 0, "faces_removed": 0}, {}
    ids = face_component_ids(len(bm.verts), starts, totals, verts)
    if mode == "keep_largest":
        doomed = {item["id"] for item in report["items"] if item["id"] != report["main"]}
    else:
        doomed = {item["id"] for item in report["items"] if item["is_floater"]}
    faces = [face for face, cid in zip(bm.faces, ids.tolist()) if cid in doomed]
    candidates = {v for f in faces for v in f.verts}
    if faces:
        bmesh.ops.delete(bm, geom=faces, context="FACES_ONLY")
        _drop_orphans(bm, candidates)
    return {"floaters_removed": len(doomed), "faces_removed": len(faces)}, {}


def _fans(vert) -> list[list]:
    """Face fans around ``vert``: faces joined through edges that touch ``vert``."""
    faces = list(vert.link_faces)
    parent = {face.index: face.index for face in faces}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for edge in vert.link_edges:
        linked = [f for f in edge.link_faces]
        for other in linked[1:]:
            parent[find(other.index)] = find(linked[0].index)
    groups: dict[int, list] = {}
    for face in faces:
        groups.setdefault(find(face.index), []).append(face)
    return list(groups.values())


def _split_edge_faces(bm, edge) -> int:
    """Keep the two largest faces on ``edge`` joined; give every other face its own vertex copies."""
    faces = sorted(edge.link_faces, key=lambda f: (-f.calc_area(), f.index))
    a, b = edge.verts
    moved = 0
    for face in faces[2:]:
        if not face.is_valid:
            continue
        copies = {a: bm.verts.new(a.co), b: bm.verts.new(b.co)}
        loop = [copies.get(v, v) for v in face.verts]
        bm.faces.new(loop, face)
        bm.faces.remove(face)
        moved += 1
    return moved


def _step_non_manifold(bm, spec, path, ctx):
    import bmesh

    strategy = spec.get("strategy", "auto")
    if strategy not in ("auto", "split_vertices", "delete_faces"):
        raise RepairError(
            "INVALID_PARAM",
            "fix_non_manifold strategy must be auto, split_vertices, or delete_faces.",
            f"{path}.strategy",
            {"valid": ["auto", "split_vertices", "delete_faces"]},
        )
    iterations = spec.get("max_iterations", 4)
    if isinstance(iterations, bool) or not isinstance(iterations, int) or iterations < 1:
        raise RepairError("INVALID_PARAM", "max_iterations must be an integer >= 1.", f"{path}.max_iterations", {})
    before = _counts(bm)["non_manifold_edges"]
    fixed = 0
    used = strategy
    for _ in range(iterations):
        bm.faces.index_update()
        bad = [e for e in bm.edges if len(e.link_faces) > 2]
        if not bad:
            break
        if strategy in ("auto", "split_vertices"):
            for edge in bad:
                if edge.is_valid and len(edge.link_faces) > 2:
                    fixed += _split_edge_faces(bm, edge)
            bm.faces.index_update()
        if strategy == "delete_faces" or (strategy == "auto" and any(len(e.link_faces) > 2 for e in bm.edges)):
            used = "delete_faces" if strategy == "delete_faces" else "split_vertices+delete_faces"
            for edge in [e for e in bm.edges if len(e.link_faces) > 2]:
                if not edge.is_valid:
                    continue
                extra = sorted(edge.link_faces, key=lambda f: (f.calc_area(), f.index))
                drop = extra[: len(extra) - 2]
                candidates = {v for f in drop for v in f.verts}
                bmesh.ops.delete(bm, geom=drop, context="FACES_ONLY")
                _drop_orphans(bm, candidates)
                fixed += len(drop)
    bm.verts.index_update()
    bm.faces.index_update()
    for vert in list(bm.verts):
        if not vert.is_valid:
            continue
        for _ in range(8):
            bm.faces.index_update()
            fans = _fans(vert)
            if len(fans) < 2:
                break
            copy = bm.verts.new(vert.co)
            for face in fans[-1]:
                loop = [copy if v is vert else v for v in face.verts]
                bm.faces.new(loop, face)
                bm.faces.remove(face)
            fixed += 1
    after = _counts(bm)["non_manifold_edges"]
    return {"non_manifold_fixed": fixed, "non_manifold_edges_before": before, "non_manifold_edges_after": after}, {
        "method": used
    }


def _loops_with_ids(bm):
    """Boundary loops of the bmesh in the same order and ids as ``hole_report``."""
    positions, starts, totals, verts = _arrays(bm)
    loops = _walk_loops(_boundary_edges(starts, totals, verts))
    loops.sort(key=lambda loop: (min(loop), len(loop), loop))
    report = hole_report(positions, starts, totals, verts)
    if report["count"] != len(loops):
        raise RepairError("INTERNAL", "Hole loops and hole_report disagree.", "fill_holes", {})
    return loops, report["items"], positions


def _keep_open_ids(keep_open, loops, items, positions, path: str) -> set[int]:
    if keep_open is None:
        return set()
    if not isinstance(keep_open, list):
        raise RepairError("INVALID_PARAM", "keep_open must be a list.", path, {})
    chosen: set[int] = set()
    for index, entry in enumerate(keep_open):
        at = f"{path}[{index}]"
        if isinstance(entry, bool):
            raise RepairError("INVALID_PARAM", "keep_open entries are hole ids or objects.", at, {})
        if isinstance(entry, dict) and "hole" in entry:
            entry = entry["hole"]
        if isinstance(entry, int) and not isinstance(entry, bool):
            if entry < 0 or entry >= len(loops):
                raise RepairError(
                    "INVALID_PARAM",
                    f"keep_open hole {entry} does not exist. There are {len(loops)} holes.",
                    at,
                    {"holes": len(loops)},
                )
            chosen.add(int(entry))
        elif isinstance(entry, dict) and "near" in entry:
            near = entry["near"]
            if not (isinstance(near, list) and len(near) == 3 and all(isinstance(c, (int, float)) for c in near)):
                raise RepairError("INVALID_PARAM", "near must be [x, y, z].", f"{at}.near", {})
            radius = _positive(entry.get("radius_m"), f"{at}.radius_m", None)
            point = np.asarray(near, dtype=np.float64)
            distances = []
            for loop in loops:
                pts = positions[np.asarray(loop)]
                distances.append(float(np.linalg.norm(pts - point, axis=1).min()))
            best = int(np.argmin(distances)) if distances else -1
            if best < 0 or (radius is not None and distances[best] > radius):
                raise RepairError("INVALID_PARAM", "keep_open near matches no hole.", at, {"distances_m": distances})
            chosen.add(best)
        else:
            raise RepairError("INVALID_PARAM", "keep_open entries are hole ids, {hole}, or {near, radius_m}.", at, {})
    return chosen


def _edge_direction_sign(bm, a: int, b: int) -> int:
    """+1 when the lone face uses a -> b, -1 when it uses b -> a."""
    edge = bm.edges.get((bm.verts[a], bm.verts[b]))
    face = edge.link_faces[0]
    for loop in face.loops:
        if loop.edge is edge:
            return 1 if loop.vert.index == a else -1
    return 1


def _fill_one_harmonic(bm, loop: list[int], order: int, max_disp, ctx) -> dict:
    n = len(loop)
    bm.verts.ensure_lookup_table()
    signs = [_edge_direction_sign(bm, loop[i], loop[(i + 1) % n]) for i in range(n)]
    ordered = list(loop) if sum(signs) >= 0 else list(reversed(loop))
    boundary = [bm.verts[i] for i in ordered]
    loop_pos = np.array([tuple(v.co) for v in boundary], dtype=np.float64)
    seed, triangles, rings = ring_fill(loop_pos)
    created = [bm.verts.new(tuple(float(c) for c in p)) for p in seed]
    nodes = boundary + created
    new_faces = []
    for tri in triangles:
        a, b, c = (nodes[i] for i in tri)
        new_faces.append(bm.faces.new((a, c, b)))
    bm.verts.index_update()
    result = {"edges": n, "new_verts": len(created), "new_faces": len(new_faces), "rings": rings, "method": "harmonic"}
    if not created:
        return result
    boundary_set = set(boundary)
    created_set = set(created)
    outer = set()
    for vert in boundary:
        for edge in vert.link_edges:
            other = edge.other_vert(vert)
            if other not in boundary_set and other not in created_set:
                outer.add(other)
    patch = list(created) + boundary + sorted(outer, key=lambda v: v.index)
    local = {v: i for i, v in enumerate(patch)}
    pairs = set()
    for vert in created + boundary:
        for edge in vert.link_edges:
            a, b = edge.verts
            if a in local and b in local:
                pairs.add((min(local[a], local[b]), max(local[a], local[b])))
    edges = np.asarray(sorted(pairs), dtype=np.int64).reshape(-1, 2)
    start = np.array([tuple(v.co) for v in patch], dtype=np.float64)
    free = np.arange(len(created), dtype=np.int64)
    solved, converged, iterations = solve_fill(start, edges, free, order)
    moved = float(np.linalg.norm(solved[free] - start[free], axis=1).max())
    result["cg_iterations"] = iterations
    result["max_move_m"] = moved
    keep_seed = False
    if not converged or not bool(np.all(np.isfinite(solved[free]))):
        keep_seed = True
        ctx["tripped"].append({
            "guard": "fill_solve",
            "detail": f"hole of {n} edges did not converge; flat seed kept.",
            "action": "flat_fallback",
        })
    elif max_disp is not None and moved > max_disp:
        keep_seed = True
        ctx["tripped"].append({
            "guard": "max_displacement_m",
            "detail": f"hole of {n} edges moved a vertex {moved:.6g} m (limit {max_disp}); flat seed kept.",
            "action": "flat_fallback",
        })
    if keep_seed:
        result["flat_fallback"] = True
    else:
        for vert, point in zip(created, solved[free]):
            vert.co = tuple(float(c) for c in point)
    return result


def _step_fill_holes(bm, spec, path, ctx):
    import bmesh

    _step_keys(
        spec,
        ("max_edges", "max_perimeter", "max_perimeter_rel", "method", "harmonic_order", "keep_open"),
        path,
    )
    method = spec.get("method", "flat")
    if method not in ("flat", "harmonic"):
        raise RepairError(
            "INVALID_PARAM",
            f"fill_holes method {method!r} is later. Use flat or harmonic.",
            f"{path}.method",
            {"valid": ["flat", "harmonic"], "later": ["curvature_aware"]},
        )
    order = spec.get("harmonic_order", 2)
    if order not in (1, 2) or isinstance(order, bool):
        raise RepairError(
            "INVALID_PARAM",
            "harmonic_order is 1 or 2. 3 is later.",
            f"{path}.harmonic_order",
            {"valid": [1, 2]},
        )
    max_edges = spec.get("max_edges")
    if max_edges is not None and (isinstance(max_edges, bool) or not isinstance(max_edges, int) or max_edges < 3):
        raise RepairError("INVALID_PARAM", "max_edges must be an integer >= 3.", f"{path}.max_edges", {})
    max_perimeter = _positive(spec.get("max_perimeter"), f"{path}.max_perimeter", None)
    max_perimeter_rel = _positive(spec.get("max_perimeter_rel"), f"{path}.max_perimeter_rel", None)
    loops, items, positions = _loops_with_ids(bm)
    keep = _keep_open_ids(spec.get("keep_open"), loops, items, positions, f"{path}.keep_open")
    diag = _diagonal(positions)
    chosen = []
    skipped = []
    for index, (loop, item) in enumerate(zip(loops, items)):
        reason = None
        if index in keep:
            reason = "keep_open"
        elif max_edges is not None and item["edges"] > max_edges:
            reason = "max_edges"
        elif max_perimeter is not None and item["perimeter_m"] > max_perimeter:
            reason = "max_perimeter"
        elif max_perimeter_rel is not None and item["perimeter_m"] > max_perimeter_rel * diag:
            reason = "max_perimeter_rel"
        if reason is None:
            chosen.append(index)
        else:
            skipped.append({"hole": index, "edges": item["edges"], "reason": reason})
    max_disp = ctx.get("max_displacement_m")
    reports = []
    faces_before = len(bm.faces)
    bm.verts.ensure_lookup_table()
    for index in chosen:
        loop = loops[index]
        # Earlier fills only add vertices after the originals, so loop ids stay valid.
        if method == "flat":
            edges = [bm.edges.get((bm.verts[loop[i]], bm.verts[loop[(i + 1) % len(loop)]])) for i in range(len(loop))]
            result = bmesh.ops.holes_fill(bm, edges=edges, sides=len(loop))
            reports.append({"edges": len(loop), "new_faces": len(result.get("faces", [])), "method": "flat"})
        else:
            reports.append(_fill_one_harmonic(bm, loop, order, max_disp, ctx))
        bm.verts.ensure_lookup_table()
    return {
        "holes_filled": len(chosen),
        "holes_skipped": len(skipped),
        "faces_added": len(bm.faces) - faces_before,
    }, {"method": method, "filled": reports, "skipped": skipped}


def _step_normals(bm, spec, path, ctx):
    import bmesh

    method = spec.get("method", "orient_outward")
    if method not in ("orient_outward", "orient_consistent"):
        raise RepairError(
            "INVALID_PARAM",
            f"fix_normals method {method!r} is later. Use orient_outward or orient_consistent.",
            f"{path}.method",
            {"valid": ["orient_outward", "orient_consistent"], "later": ["recompute", "auto_smooth_from_angle"]},
        )
    faces = list(bm.faces)
    before = [tuple(f.normal) for f in faces]
    if faces:
        bmesh.ops.recalc_face_normals(bm, faces=faces)
    flipped = 0
    for face, old in zip(faces, before):
        if face.is_valid and sum(a * b for a, b in zip(face.normal, old)) < 0.0:
            flipped += 1
    return {"normals_flipped": flipped}, {"method": method}


_STEPS = {
    "weld": (_step_weld, ("merge_dist",)),
    "remove_degenerate": (_step_degenerate, ("min_area_rel",)),
    "remove_floaters": (_step_floaters, ("mode", "max_faces_frac", "max_volume_frac", "max_gap_rel")),
    "fix_non_manifold": (_step_non_manifold, ("strategy", "max_iterations")),
    "fill_holes": (_step_fill_holes, None),
    "fix_normals": (_step_normals, ("method",)),
}


def resolve_pipeline(preset, pipeline):
    """Return ``(steps, source, warnings)``. Later ops and presets are INVALID_PARAM."""
    warnings: list[dict] = []
    if pipeline is not None:
        if not isinstance(pipeline, list) or not pipeline:
            raise RepairError("INVALID_PARAM", "pipeline must be a non-empty list.", "pipeline", {})
        steps = []
        for index, spec in enumerate(pipeline):
            path = f"pipeline[{index}]"
            name = spec.get("op") if isinstance(spec, dict) else None
            if name in _LATER_OPS:
                raise RepairError(
                    "INVALID_PARAM",
                    f"op {name!r} is later (blinder_mesh_repair T8). Implemented: {list(_IMPLEMENTED)}.",
                    f"{path}.op",
                    {"later": [name], "implemented": list(_IMPLEMENTED)},
                )
            if name not in _STEPS:
                raise RepairError(
                    "INVALID_PARAM",
                    f"Unknown op {name!r}. Implemented: {list(_IMPLEMENTED)}.",
                    f"{path}.op",
                    {"implemented": list(_IMPLEMENTED)},
                )
            allowed = _STEPS[name][1]
            if allowed is not None:
                _step_keys(spec, allowed, path)
            steps.append(dict(spec))
        return steps, "given", warnings
    if preset is None:
        raise RepairError(
            "INVALID_PARAM",
            "Give preset or pipeline.",
            "preset",
            {"presets": sorted(_PRESETS), "ops": list(_IMPLEMENTED)},
        )
    if preset in _PRESETS:
        later = _PRESET_LATER[preset]
        if later:
            warnings.append({
                "code": "STEP_LATER",
                "message": f"Preset {preset} also runs {later} in the spec. Those steps are later and were skipped.",
                "path": "preset",
            })
        return [dict(step) for step in _PRESETS[preset]], "preset", warnings
    if preset in _LATER_PRESETS:
        raise RepairError(
            "INVALID_PARAM",
            f"preset {preset!r} is later. Available: {sorted(_PRESETS)}.",
            "preset",
            {"later": [preset], "available": sorted(_PRESETS)},
        )
    raise RepairError(
        "INVALID_PARAM", f"Unknown preset {preset!r}.", "preset", {"available": sorted(_PRESETS)}
    )


def _checkpoint_name(checkpoint, request_id) -> str:
    if isinstance(checkpoint, str):
        name = checkpoint
    elif isinstance(request_id, str) and request_id:
        name = "repair:" + request_id
    else:
        name = "repair"
    size = len(name.encode("utf-8"))
    if not name or size > 63:
        raise RepairError("INVALID_PARAM", "checkpoint name must be 1 to 63 UTF-8 bytes.", "checkpoint", {"bytes": size})
    return name


def _lookup(name, path: str):
    import blinder

    if not isinstance(name, str) or not name:
        raise RepairError("INVALID_PARAM", "object must be a non-empty string.", path, {})
    obj = blinder.data.objects.get(name)
    if obj is None:
        raise RepairError("OBJECT_NOT_FOUND", f"No object named {name!r}.", path, {})
    if obj.type != "MESH" or not isinstance(obj.data, blinder.types.Mesh):
        raise RepairError("NOT_A_MESH", f"Object {name!r} is {obj.type}, not a mesh.", path, {"type": str(obj.type)})
    return obj


def _parse_guards(guards) -> float | None:
    if guards is None:
        return None
    if not isinstance(guards, dict):
        raise RepairError("INVALID_PARAM", "guards must be an object.", "guards", {})
    bad = sorted(set(guards) - {"max_displacement_m"})
    if bad:
        raise RepairError(
            "INVALID_PARAM",
            f"Unknown guard {bad[0]!r}. Valid: ['max_displacement_m'].",
            f"guards.{bad[0]}",
            {"valid_keys": ["max_displacement_m"]},
        )
    return _positive(guards.get("max_displacement_m"), "guards.max_displacement_m", None, allow_zero=False)


def repair(
    worker,
    object: str,
    preset: str | None = None,
    pipeline: list | None = None,
    guards: dict | None = None,
    dry_run: bool = False,
    checkpoint=None,
    request_id=None,
    seed: int = 0,
    **extra,
):
    """Run the repair pipeline. Returns the envelope, or ``{ok: false, error}``."""
    started = time.perf_counter()
    rid = request_id if isinstance(request_id, str) else None
    try:
        if extra:
            unknown = sorted(extra)
            raise RepairError(
                "INVALID_PARAM",
                f"Unknown key {unknown[0]!r}. Valid keys: {list(_TOP_KEYS)}.",
                unknown[0],
                {"valid_keys": list(_TOP_KEYS), "unknown": unknown},
            )
        if not isinstance(dry_run, bool):
            raise RepairError("INVALID_PARAM", "dry_run must be a boolean.", "dry_run", {})
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise RepairError("INVALID_PARAM", "seed must be an integer.", "seed", {})
        if request_id is not None and (not isinstance(request_id, str) or not request_id):
            raise RepairError("INVALID_PARAM", "request_id must be a non-empty string.", "request_id", {})
        if checkpoint is not None and not isinstance(checkpoint, (bool, str)):
            raise RepairError("INVALID_PARAM", "checkpoint must be a boolean or a string.", "checkpoint", {})
        want_checkpoint = not dry_run and checkpoint is not False
        if want_checkpoint:
            _checkpoint_name(checkpoint, request_id)
        max_disp = _parse_guards(guards)
        steps, source, warnings = resolve_pipeline(preset, pipeline)
        obj = _lookup(object, "object")
        return _execute(
            worker, obj, steps, source, warnings, max_disp, dry_run, want_checkpoint, checkpoint, rid, seed, started
        )
    except RepairError as exc:
        return exc.as_dict(rid)


def _execute(worker, obj, steps, source, warnings, max_disp, dry_run, want_checkpoint, checkpoint, rid, seed, started):
    import bmesh

    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        if not _finite(bm):
            raise RepairError("INVALID_MESH", "The mesh has non-finite coordinates.", "object", {})
        base_positions, *_ = _arrays(bm)
        before = _counts(bm)
        ctx = {"tripped": [], "max_displacement_m": max_disp}
        reports = []
        for index, spec in enumerate(steps):
            path = f"pipeline[{index}]" if source == "given" else f"preset.steps[{index}]"
            step_before = _counts(bm)
            step_started = time.perf_counter()
            func = _STEPS[spec["op"]][0]
            counts, extra = func(bm, spec, path, ctx)
            bm.verts.index_update()
            bm.faces.index_update()
            step_after = _counts(bm)
            entry = {
                "index": index,
                "op": spec["op"],
                "elapsed_ms": int(round((time.perf_counter() - step_started) * 1000)),
                "changed": step_before != step_after or any(
                    isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
                    for k, v in counts.items()
                    if k.endswith(("removed", "added", "filled", "fixed", "flipped"))
                ),
                "before": step_before,
                "after": step_after,
                "counts": counts,
            }
            entry.update(extra)
            reports.append(entry)
        after = _counts(bm)
        result_positions, *_ = _arrays(bm)
        aborted = None
        if not _finite(bm):
            aborted = "non-finite coordinates in the result"
        elif after["non_manifold_edges"] > before["non_manifold_edges"]:
            aborted = (
                f"non-manifold edges rose from {before['non_manifold_edges']} to {after['non_manifold_edges']}"
            )
        if aborted:
            ctx["tripped"].append({"guard": "no_worse", "detail": aborted + "; nothing written.", "action": "aborted"})
        changed = (
            before != after
            or result_positions.shape != base_positions.shape
            or not np.array_equal(result_positions, base_positions)
        )
        committed = False
        checkpoint_info = None
        if changed and not dry_run and aborted is None:
            if want_checkpoint:
                checkpoint_info = worker._create_checkpoint(_checkpoint_name(checkpoint, rid))
            from ..optimize import _ensure_single_user_mesh

            target = _ensure_single_user_mesh(obj)
            bm.to_mesh(target)
            target.update()
            committed = True
        final_hash = _hash_positions(result_positions if aborted is None else base_positions)
    finally:
        bm.free()
    return {
        "ok": True,
        "request_id": rid,
        "committed": committed,
        "device": {
            "used": "cpu",
            "name": "cpu",
            "queued_ms": 0,
            "elapsed_ms": int(round((time.perf_counter() - started) * 1000)),
            "threads": 1,
        },
        "determinism": {"seed": seed, "base_hash": _hash_positions(base_positions), "result_hash": final_hash},
        "dry_run": dry_run,
        "object": obj.name,
        "pipeline": {"resolved": steps, "source": source},
        "steps": reports,
        "stats": {"before": before, "after": before if aborted else after},
        "warnings": warnings,
        "guards": {"tripped": ctx["tripped"]},
        "checkpoint": checkpoint_info,
    }
