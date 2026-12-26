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
(``aborted``).

``decimate`` calls ``optimize._apply_decimate_modifier`` on a temporary object. The guard
vertex group is written in one pass (uniform weights, or one array), on the task pool
past 4096 vertices. A vertex-group
weight limits collapse (weight 0 is kept). Hausdorff and silhouette guards bisect the ratio
when the first target misses the budget. The temporary group and the modifier are removed
before the call returns. A miss after the retries is ``GUARD_ABORT`` and the caller's mesh is
not written.

``fix_self_intersections`` is the local union in ``selfx.fix_local``. Shells that are not in
an intersection pair keep their coordinates. ``denoise`` calls sculpt ``detail_smooth``
(``frequency_split``); it does not implement another smoother.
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
    "fix_non_manifold, fill_holes, fix_normals, fix_self_intersections, denoise, decimate, "
    "remove_internal, close_shell, recenter, triangulate, quadify, voxel_remesh, and quad_remesh, "
    "with presets ai_generated, scan, minimal, auto, cad_import, game_ready, and print_ready. "
    "Floaters are small shells that touch or sit inside the main shell, or sit farther than "
    "0.02 of the bounding-box diagonal (blinder_mesh_stats parts rule). A small shell in the "
    "open gap between those stays. The main shell is never removed. "
    "mode small then fills boundary loops whose perimeter is at most half that diagonal, "
    "so removing a shell that sat on an opening does not leave the hole. A longer opening stays. "
    "keep_largest only deletes the other shells. "
    "fill_holes method flat, harmonic (matrix-free conjugate gradient, harmonic_order 1 or 2, default 2), "
    "or curvature_aware (harmonic solve with a sphere-fit curvature seed from the boundary). "
    "A hole that is not a single boundary, or whose fill triangle already exists, is skipped and the rest of the pipeline continues. "
    "An unexpected bmesh error is MESH_OP_FAILED and writes nothing. "
    "max_edges / max_perimeter / max_perimeter_rel choose which holes fill; keep_open lists hole indices "
    "(ids from blinder_mesh_stats holes), {hole: i}, or {near: [x,y,z], radius_m} that stay open. "
    "weld merge_dist defaults to 1e-6 of the bounding-box diagonal. "
    "decimate calls optimize._apply_decimate_modifier (collapse) with one temporary vertex group. "
    "Weight 0 is not collapsed; weight 1 collapses at the normal quadric cost. "
    "error_budget is a Hausdorff limit in metres. The silhouette guard defaults to canonical-view IoU 0.995. "
    "If the first ratio misses either guard, the ratio is bisected upward (4 retries unless quality says otherwise) "
    "and applied again from the pre-decimate mesh. The guard group and the decimate modifier are removed "
    "before the call returns, including when a retry fails. A result that cannot meet the budget is GUARD_ABORT "
    "and the mesh is not written. "
    "fix_self_intersections method local_retriangulate unions only the shells that intersect and reports "
    "volume_delta_m3 in cubic metres. Shells with no intersection pair keep their coordinates. "
    "remove_and_fill deletes the intersecting faces and fills the openings with harmonic fill. "
    "voxel_resolve voxel-remeshes at the given voxel size. "
    "denoise calls sculpt detail_smooth (method frequency_split, the existing low-pass). scale is metres. "
    "Boundary vertices stay put so an open shell does not shrink. "
    "bilateral and taubin are not a second smoother. "
    "Presets: ai_generated = weld, remove_degenerate, remove_floaters, fix_non_manifold, "
    "fill_holes(max_edges 16, harmonic), fix_normals, denoise(frequency_split), decimate(ratio 0.95, error_budget 0.5 m). "
    "scan = weld, remove_floaters, fix_non_manifold, fill_holes(harmonic), fix_normals, "
    "fix_self_intersections(local_retriangulate), denoise(frequency_split, strength 0.35), "
    "decimate(ratio 0.95, error_budget 0.5 m). "
    "minimal = weld, remove_degenerate, fix_normals. "
    "remove_internal deletes interior faces whose two offset sides both sit inside the solid, "
    "and duplicate faces that share a vertex set. "
    "close_shell fills every remaining boundary loop. "
    "recenter mode ground (default) centres XY on the origin and rests min-Z on Z=0; "
    "mode centroid moves the vertex centroid to the origin. "
    "triangulate calls bmesh.ops.triangulate. quadify calls bmesh.ops.join_triangles. "
    "voxel_remesh calls optimize.remesh_voxel on a temporary object. "
    "quad_remesh calls remesh.remesh_quadriflow (QuadriFlow) on a temporary object. "
    "Presets: auto diagnoses non-manifold edges, holes, loose parts, inverted normals, and "
    "degenerate faces, then runs the matching cleanup. "
    "cad_import = weld, remove_degenerate, fix_normals, remove_floaters, fix_non_manifold(split_vertices). "
    "game_ready = weld, remove_degenerate, remove_floaters, fix_normals, triangulate. "
    "print_ready = weld, remove_floaters, fix_non_manifold, close_shell, fill_holes, "
    "fix_normals(orient_outward), recenter(ground). "
    "ai_generated, scan, and minimal keep their previous pipelines. "
    "Lengths are metres. Unknown keys are INVALID_PARAM and list the valid keys. "
    "dry_run runs the plan on a copy and writes nothing: committed false, no undo step. "
    "checkpoint defaults to true when not a dry_run (undo name at most 63 UTF-8 bytes, repair:<request_id> or repair). "
    "guards.max_displacement_m: a harmonic fill vertex moved farther than this from its flat seed keeps the seed. "
    "Built-in guards: non-finite coordinates refuse the call; more non-manifold edges or non-finite output than the input "
    "writes nothing. Connectivity changes rebuild the mesh from bmesh; UV and attributes are not transferred by this unit. "
    "Device is cpu. Errors are {ok: false, error: {code, message, path, details}}."
)

_TOP_KEYS = ("object", "preset", "pipeline", "guards", "dry_run", "checkpoint", "request_id", "seed")

_IMPLEMENTED = (
    "weld",
    "remove_degenerate",
    "remove_floaters",
    "fix_non_manifold",
    "fill_holes",
    "fix_normals",
    "fix_self_intersections",
    "denoise",
    "decimate",
    "remove_internal",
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
        {"op": "denoise", "method": "frequency_split", "strength": 0.5},
        {"op": "decimate", "ratio": 0.95, "error_budget": 0.5},
    ),
    "scan": (
        {"op": "weld"},
        {"op": "remove_floaters", "mode": "small"},
        {"op": "fix_non_manifold", "strategy": "auto"},
        {"op": "fill_holes", "method": "harmonic"},
        {"op": "fix_normals", "method": "orient_outward"},
        {"op": "fix_self_intersections", "method": "local_retriangulate"},
        {"op": "denoise", "method": "frequency_split", "strength": 0.35},
        {"op": "decimate", "ratio": 0.95, "error_budget": 0.5},
    ),
    "minimal": (
        {"op": "weld"},
        {"op": "remove_degenerate"},
        {"op": "fix_normals", "method": "orient_outward"},
    ),
    "cad_import": (
        {"op": "weld"},
        {"op": "remove_degenerate"},
        {"op": "fix_normals", "method": "orient_outward"},
        {"op": "remove_floaters", "mode": "small"},
        {"op": "fix_non_manifold", "strategy": "split_vertices"},
    ),
    "game_ready": (
        {"op": "weld"},
        {"op": "remove_degenerate"},
        {"op": "remove_floaters", "mode": "small"},
        {"op": "fix_normals", "method": "orient_outward"},
        {"op": "triangulate"},
    ),
    "print_ready": (
        {"op": "weld"},
        {"op": "remove_floaters", "mode": "small"},
        {"op": "fix_non_manifold", "strategy": "auto"},
        {"op": "close_shell"},
        {"op": "fill_holes", "method": "harmonic"},
        {"op": "fix_normals", "method": "orient_outward"},
        {"op": "recenter", "mode": "ground"},
    ),
}
_PRESET_LATER = {
    "ai_generated": [],
    "scan": [],
    "minimal": [],
    "cad_import": [],
    "game_ready": [],
    "print_ready": [],
    "auto": [],
}
_GUARD_GROUP = "_blinder_repair_guard"
_DECIMATE_RETRIES = {"fast": 2, "balanced": 4, "best": 8}
_WEIGHT_KEYS = ("silhouette", "features", "curvature", "uv_seams", "boundary", "mask")
_GUARD_KEYS = (
    "max_displacement_m",
    "max_hausdorff_m",
    "max_hausdorff_rel",
    "max_volume_change_pct",
    "require_silhouette_iou",
)
_AUTO_PRESET = "auto"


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


def _fit_sphere(points: np.ndarray) -> tuple[np.ndarray, float, bool]:
    """Algebraic sphere fit. ``ok`` is false when the points are nearly planar."""
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    if len(pts) < 4:
        centre = pts.mean(axis=0) if len(pts) else np.zeros(3)
        radius = float(np.linalg.norm(pts - centre, axis=1).mean()) if len(pts) else 0.0
        return centre, radius, False
    matrix = np.concatenate([2.0 * pts, np.ones((len(pts), 1))], axis=1)
    rhs = np.sum(pts * pts, axis=1)
    try:
        solution, *_ = np.linalg.lstsq(matrix, rhs, rcond=None)
    except np.linalg.LinAlgError:
        centre = pts.mean(axis=0)
        return centre, float(np.linalg.norm(pts - centre, axis=1).mean()), False
    centre = solution[:3]
    radius_sq = float(solution[3] + np.dot(centre, centre))
    if radius_sq <= 1e-16 or not np.all(np.isfinite(solution)):
        fallback = pts.mean(axis=0)
        return fallback, float(np.linalg.norm(pts - fallback, axis=1).mean()), False
    radius = math.sqrt(radius_sq)
    residual = float(np.mean(np.abs(np.linalg.norm(pts - centre, axis=1) - radius)))
    planar = residual > 0.25 * max(radius, 1e-8)
    return centre, radius, not planar


def curvature_seed(loop_positions: np.ndarray) -> tuple[np.ndarray, list[tuple[int, int, int]], int]:
    """Ring fill whose interior seed is projected onto the boundary sphere when the fit holds."""
    seed, triangles, rings = ring_fill(loop_positions)
    if len(seed) == 0:
        return seed, triangles, rings
    centre, radius, ok = _fit_sphere(loop_positions)
    if not ok or radius <= 1e-12:
        return seed, triangles, rings
    projected = seed.copy()
    for index, point in enumerate(seed):
        delta = point - centre
        length = float(np.linalg.norm(delta))
        if length <= 1e-12:
            # Keep the centre on the sphere along the mean boundary normal direction.
            outward = loop_positions.mean(axis=0) - centre
            norm = float(np.linalg.norm(outward))
            if norm <= 1e-12:
                continue
            projected[index] = centre + outward * (radius / norm)
        else:
            projected[index] = centre + delta * (radius / length)
    return projected, triangles, rings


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
    if spec.get("min_edge") is None:
        dist = max(1e-9 * diag, 1e-12)
    else:
        dist = _positive(spec.get("min_edge"), f"{path}.min_edge", None)
    faces_before = len(bm.faces)
    verts_before = len(bm.verts)
    touched = [v for v in bm.verts if v.link_faces]
    if bm.edges:
        bmesh.ops.dissolve_degenerate(bm, edges=list(bm.edges), dist=dist)
    flat = [f for f in bm.faces if f.calc_area() <= area_rel * diag * diag]
    if flat:
        bmesh.ops.delete(bm, geom=flat, context="FACES_ONLY")
    _drop_orphans(bm, touched)
    return {
        "faces_removed": faces_before - len(bm.faces),
        "verts_removed": verts_before - len(bm.verts),
        "min_edge": dist,
    }, {}


# A hole longer than this fraction of the mesh diagonal is an opening, not debris.
_SMALL_HOLE_OF_DIAGONAL = 0.5


def _fill_bounded_holes(bm, diag: float) -> int:
    """Fill boundary loops whose perimeter is at most half of ``diag``.

    Flat fill only. A longer loop is left so a bowl or a cut-open shell stays open.
    """
    import bmesh

    if diag <= 0.0:
        return 0
    positions, starts, totals, verts = _arrays(bm)
    loops = _walk_loops(_boundary_edges(starts, totals, verts))
    if not loops:
        return 0
    limit = _SMALL_HOLE_OF_DIAGONAL * float(diag)
    filled = 0
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    for loop in loops:
        idx = np.asarray(loop, dtype=np.int32)
        pts = positions[idx]
        perimeter = float(np.linalg.norm(np.roll(pts, -1, axis=0) - pts, axis=1).sum())
        if perimeter > limit or len(loop) < 3:
            continue
        edges = []
        valid = True
        for offset in range(len(loop)):
            edge = bm.edges.get((bm.verts[loop[offset]], bm.verts[loop[(offset + 1) % len(loop)]]))
            if edge is None or not edge.is_boundary:
                valid = False
                break
            edges.append(edge)
        if not valid:
            continue
        try:
            bmesh.ops.holes_fill(bm, edges=edges, sides=len(loop))
        except (ValueError, RuntimeError):
            continue
        filled += 1
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
    return filled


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
        return {"floaters_removed": 0, "faces_removed": 0, "holes_filled": 0}, {}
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
        return {"floaters_removed": 0, "faces_removed": 0, "holes_filled": 0}, {}
    ids = face_component_ids(len(bm.verts), starts, totals, verts)
    if mode == "keep_largest":
        doomed = {item["id"] for item in report["items"] if item["id"] != report["main"]}
    else:
        doomed = {item["id"] for item in report["items"] if item["is_floater"]}
    faces = [face for face, cid in zip(bm.faces, ids.tolist()) if cid in doomed]
    candidates = {v for f in faces for v in f.verts}
    holes_filled = 0
    if faces:
        bmesh.ops.delete(bm, geom=faces, context="FACES_ONLY")
        _drop_orphans(bm, candidates)
        # Deleting a shell that sat on an opening leaves that opening. Close the
        # short ones. keep_largest stays a delete, matching its previous result.
        if mode == "small":
            holes_filled = _fill_bounded_holes(bm, diag)
    return {
        "floaters_removed": len(doomed),
        "faces_removed": len(faces),
        "holes_filled": holes_filled,
    }, {}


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
        try:
            bm.faces.new(loop, face)
        except ValueError:
            for vert in copies.values():
                if vert.is_valid and not vert.link_faces:
                    bm.verts.remove(vert)
            continue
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
    # Face indices are refreshed once. A 4M-triangle mesh was calling
    # index_update on every vertex, which walks every face and does not finish.
    # Indices change only when a vertex is actually split.
    for vert in list(bm.verts):
        if not vert.is_valid:
            continue
        for _ in range(8):
            fans = _fans(vert)
            if len(fans) < 2:
                break
            copy = bm.verts.new(vert.co)
            placed = False
            for face in fans[-1]:
                if not face.is_valid:
                    continue
                loop = [copy if v is vert else v for v in face.verts]
                try:
                    bm.faces.new(loop, face)
                except ValueError:
                    break
                bm.faces.remove(face)
                placed = True
            if placed:
                fixed += 1
                bm.faces.index_update()
            elif copy.is_valid and not copy.link_faces:
                bm.verts.remove(copy)
    wires = [edge for edge in bm.edges if edge.is_valid and not edge.link_faces]
    if wires:
        touched = {vert for edge in wires for vert in edge.verts}
        bmesh.ops.delete(bm, geom=wires, context="EDGES")
        _drop_orphans(bm, touched)
        fixed += len(wires)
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


def _discard_created(bm, faces, verts) -> None:
    """Drop faces and verts created for a hole fill that cannot be committed."""
    import bmesh

    live_faces = [face for face in faces if face.is_valid]
    if live_faces:
        bmesh.ops.delete(bm, geom=live_faces, context="FACES_ONLY")
    live_verts = [vert for vert in verts if vert.is_valid and not vert.link_faces]
    if live_verts:
        bmesh.ops.delete(bm, geom=live_verts, context="VERTS")


def _boundary_loop_ok(bm, loop: list[int]) -> bool:
    """True when ``loop`` is a simple closed boundary of edges used by exactly one face."""
    if len(loop) < 3 or len(set(loop)) != len(loop):
        return False
    bm.verts.ensure_lookup_table()
    count = len(loop)
    for index in range(count):
        a = bm.verts[loop[index]]
        b = bm.verts[loop[(index + 1) % count]]
        if not a.is_valid or not b.is_valid:
            return False
        edge = bm.edges.get((a, b))
        if edge is None or len(edge.link_faces) != 1:
            return False
    return True


def _edge_direction_sign(bm, a: int, b: int) -> int:
    """+1 when the lone face uses a -> b, -1 when it uses b -> a."""
    edge = bm.edges.get((bm.verts[a], bm.verts[b]))
    face = edge.link_faces[0]
    for loop in face.loops:
        if loop.edge is edge:
            return 1 if loop.vert.index == a else -1
    return 1


def _fill_one_harmonic(bm, loop: list[int], order: int, max_disp, ctx, *, method: str = "harmonic") -> dict:
    n = len(loop)
    bm.verts.ensure_lookup_table()
    signs = [_edge_direction_sign(bm, loop[i], loop[(i + 1) % n]) for i in range(n)]
    ordered = list(loop) if sum(signs) >= 0 else list(reversed(loop))
    boundary = [bm.verts[i] for i in ordered]
    loop_pos = np.array([tuple(v.co) for v in boundary], dtype=np.float64)
    seed_fn = curvature_seed if method == "curvature_aware" else ring_fill
    seed, triangles, rings = seed_fn(loop_pos)
    created = [bm.verts.new(tuple(float(c) for c in p)) for p in seed]
    nodes = boundary + created
    new_faces = []
    try:
        for tri in triangles:
            a, b, c = (nodes[i] for i in tri)
            if bm.faces.get((a, c, b)) is not None:
                raise ValueError("face already exists")
            new_faces.append(bm.faces.new((a, c, b)))
    except ValueError:
        _discard_created(bm, new_faces, created)
        return {
            "edges": n,
            "new_verts": 0,
            "new_faces": 0,
            "rings": rings,
            "method": method,
            "skipped": True,
            "reason": "existing_face",
        }
    bm.verts.index_update()
    result = {"edges": n, "new_verts": len(created), "new_faces": len(new_faces), "rings": rings, "method": method}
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
    if method not in ("flat", "harmonic", "curvature_aware"):
        raise RepairError(
            "INVALID_PARAM",
            f"fill_holes method {method!r} is not flat, harmonic, or curvature_aware.",
            f"{path}.method",
            {"valid": ["flat", "harmonic", "curvature_aware"]},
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
        if not _boundary_loop_ok(bm, loop):
            skipped.append({"hole": index, "edges": len(loop), "reason": "not_boundary"})
            continue
        try:
            if method == "flat":
                edges = [bm.edges.get((bm.verts[loop[i]], bm.verts[loop[(i + 1) % len(loop)]])) for i in range(len(loop))]
                result = bmesh.ops.holes_fill(bm, edges=edges, sides=len(loop))
                reports.append({"edges": len(loop), "new_faces": len(result.get("faces", [])), "method": "flat"})
            else:
                fill_method = "curvature_aware" if method == "curvature_aware" else "harmonic"
                fill_order = 2 if method == "curvature_aware" else order
                outcome = _fill_one_harmonic(bm, loop, fill_order, max_disp, ctx, method=fill_method)
                if outcome.get("skipped"):
                    skipped.append({
                        "hole": index,
                        "edges": len(loop),
                        "reason": outcome.get("reason", "existing_face"),
                    })
                else:
                    reports.append(outcome)
        except ValueError as exc:
            skipped.append({"hole": index, "edges": len(loop), "reason": "face_exists", "detail": str(exc)})
        bm.verts.ensure_lookup_table()
    return {
        "holes_filled": len(reports),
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


def _to_world(local: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    coords = np.asarray(local, dtype=np.float64).reshape(-1, 3)
    if len(coords) == 0:
        return coords.reshape(0, 3)
    transform = np.asarray(matrix, dtype=np.float64)
    if transform.shape != (4, 4) or np.allclose(transform, np.eye(4), atol=1e-12, rtol=0.0):
        return np.array(coords, dtype=np.float64, copy=True)
    homo = np.concatenate([coords, np.ones((len(coords), 1), dtype=np.float64)], axis=1)
    return (homo @ transform.T)[:, :3]


def _fan_surface(local: np.ndarray, starts, totals, loops, matrix: np.ndarray):
    from ..sculpt.mesh import fan_triangles

    world = _to_world(local, matrix)
    triangles = fan_triangles(starts, totals, loops) if len(totals) else np.zeros((0, 3), dtype=np.int32)
    return world, triangles


def _surface_from_mesh(mesh, matrix: np.ndarray):
    mesh.update()
    count = len(mesh.vertices)
    local = np.empty((count, 3), dtype=np.float64)
    if count:
        mesh.vertices.foreach_get("co", local.ravel())
    face_count = len(mesh.polygons)
    if face_count == 0:
        empty = np.zeros(0, dtype=np.int32)
        return _fan_surface(local, empty, empty, empty, matrix)
    starts = np.empty(face_count, dtype=np.int32)
    totals = np.empty(face_count, dtype=np.int32)
    mesh.polygons.foreach_get("loop_start", starts)
    mesh.polygons.foreach_get("loop_total", totals)
    loops = np.empty(len(mesh.loops), dtype=np.int32)
    if len(mesh.loops):
        mesh.loops.foreach_get("vertex_index", loops)
    return _fan_surface(local, starts, totals, loops, matrix)


def _max_vertex_distance(points: np.ndarray, target_positions: np.ndarray, target_tris: np.ndarray) -> float:
    if len(points) == 0:
        return 0.0
    if len(target_positions) == 0 or len(target_tris) == 0:
        return 1e9
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    vertices = [Vector((float(point[0]), float(point[1]), float(point[2]))) for point in target_positions]
    polygons = [(int(tri[0]), int(tri[1]), int(tri[2])) for tri in target_tris]
    tree = BVHTree.FromPolygons(vertices, polygons, all_triangles=True)
    worst = 0.0
    for point in points:
        found = tree.find_nearest((float(point[0]), float(point[1]), float(point[2])))
        if found is None or found[0] is None:
            return 1e9
        worst = max(worst, float(found[3]))
    return worst


def _hausdorff_m(pos_a, tris_a, pos_b, tris_b) -> float:
    forward = _max_vertex_distance(pos_a, pos_b, tris_b)
    backward = _max_vertex_distance(pos_b, pos_a, tris_a)
    return float(max(forward, backward))


def _raster_mask(points, triangles, axis: int, origin: np.ndarray, span: np.ndarray, resolution: int) -> np.ndarray:
    mask = np.zeros((resolution, resolution), dtype=bool)
    if len(points) == 0 or len(triangles) == 0:
        return mask
    axes = [index for index in range(3) if index != axis]
    uv = (points[:, axes] - origin[axes]) / span[axes]
    pixels = uv * (resolution - 1)
    for tri in triangles:
        pts = pixels[tri]
        if not np.all(np.isfinite(pts)):
            continue
        min_p = np.clip(np.floor(np.min(pts, axis=0)).astype(int), 0, resolution - 1)
        max_p = np.clip(np.ceil(np.max(pts, axis=0)).astype(int), 0, resolution - 1)
        if max_p[0] < min_p[0] or max_p[1] < min_p[1]:
            continue
        area = (pts[1, 0] - pts[0, 0]) * (pts[2, 1] - pts[0, 1]) - (pts[2, 0] - pts[0, 0]) * (pts[1, 1] - pts[0, 1])
        if abs(float(area)) < 1e-12:
            continue
        xs = np.arange(int(min_p[0]), int(max_p[0]) + 1)
        ys = np.arange(int(min_p[1]), int(max_p[1]) + 1)
        grid_x, grid_y = np.meshgrid(xs, ys, indexing="xy")
        v0 = pts[1] - pts[0]
        v1 = pts[2] - pts[0]
        v2 = np.stack([grid_x - pts[0, 0], grid_y - pts[0, 1]], axis=-1)
        dot00 = float(v0 @ v0)
        dot01 = float(v0 @ v1)
        dot11 = float(v1 @ v1)
        denom = dot00 * dot11 - dot01 * dot01
        if abs(denom) < 1e-16:
            continue
        inv = 1.0 / denom
        dot02 = v2 @ v0
        dot12 = v2 @ v1
        bary_u = (dot11 * dot02 - dot01 * dot12) * inv
        bary_v = (dot00 * dot12 - dot01 * dot02) * inv
        inside = (bary_u >= -1e-6) & (bary_v >= -1e-6) & (bary_u + bary_v <= 1.0 + 1e-6)
        if np.any(inside):
            mask[grid_y[inside], grid_x[inside]] = True
    return mask


def _silhouette_iou(pos_a, tris_a, pos_b, tris_b, resolution: int = 64) -> float:
    """Minimum IoU over the three axis-aligned orthographic views.

    Front and back of an opaque mesh share a mask, so the three axes are the
    six canonical views.
    """
    if len(pos_a) == 0 and len(pos_b) == 0:
        return 1.0
    parts = [item for item in (pos_a, pos_b) if len(item)]
    if not parts:
        return 1.0
    both = np.vstack(parts)
    low = both.min(axis=0)
    high = both.max(axis=0)
    span = np.maximum(high - low, 1e-9)
    pad = span * 0.01
    origin = low - pad
    span = span + 2.0 * pad
    scores = []
    for axis in range(3):
        mask_a = _raster_mask(pos_a, tris_a, axis, origin, span, resolution)
        mask_b = _raster_mask(pos_b, tris_b, axis, origin, span, resolution)
        intersection = int(np.count_nonzero(mask_a & mask_b))
        union = int(np.count_nonzero(mask_a | mask_b))
        scores.append(1.0 if union == 0 else intersection / union)
    return float(min(scores))


def _unit_interval(value, path: str) -> float:
    number = _positive(value, path, allow_zero=True)
    if number > 1.0:
        raise RepairError("INVALID_PARAM", f"{path} must be from 0 to 1.", path, {})
    return number


def _parse_silhouette_guard(value, path: str) -> float:
    if not isinstance(value, dict):
        raise RepairError(
            "INVALID_PARAM",
            "require_silhouette_iou must be an object with min. cameras, when set, is canonical6.",
            path,
            {"valid_keys": ["min", "cameras"]},
        )
    bad = sorted(set(value) - {"min", "cameras"})
    if bad:
        raise RepairError(
            "INVALID_PARAM",
            f"Unknown key {bad[0]!r}. Valid keys: ['min', 'cameras'].",
            f"{path}.{bad[0]}",
            {"valid_keys": ["min", "cameras"]},
        )
    if "cameras" in value and value["cameras"] != "canonical6":
        raise RepairError(
            "INVALID_PARAM",
            "require_silhouette_iou.cameras must be canonical6.",
            f"{path}.cameras",
            {"valid": ["canonical6"]},
        )
    if "min" not in value:
        raise RepairError(
            "INVALID_PARAM",
            "require_silhouette_iou requires min.",
            path,
            {"valid_keys": ["min", "cameras"]},
        )
    return _unit_interval(value["min"], f"{path}.min")


def _weight_number(value, path: str) -> float:
    return _positive(value, path, allow_zero=True)


def _edge_angle_deg(edge) -> float:
    faces = edge.link_faces
    if len(faces) != 2:
        return 180.0
    dot = max(-1.0, min(1.0, float(faces[0].normal.dot(faces[1].normal))))
    return math.degrees(math.acos(dot))


def _mark(preserve: np.ndarray, verts, amount: float) -> None:
    for vert in verts:
        if vert.is_valid:
            preserve[vert.index] = max(float(preserve[vert.index]), amount)


def _collapse_weights(bm, spec: dict, path: str, obj) -> np.ndarray:
    """Map preservation weights to decimate weights. 0 is never collapsed."""
    count = len(bm.verts)
    preserve = np.zeros(count, dtype=np.float64)
    weights = spec.get("weights")
    if weights is None:
        return np.ones(count, dtype=np.float64)
    if not isinstance(weights, dict):
        raise RepairError("INVALID_PARAM", "weights must be an object.", f"{path}.weights", {"valid_keys": list(_WEIGHT_KEYS)})
    bad = sorted(set(weights) - set(_WEIGHT_KEYS))
    if bad:
        raise RepairError(
            "INVALID_PARAM",
            f"Unknown weights key {bad[0]!r}. Valid keys: {list(_WEIGHT_KEYS)}.",
            f"{path}.weights.{bad[0]}",
            {"valid_keys": list(_WEIGHT_KEYS)},
        )
    bm.normal_update()
    if "boundary" in weights:
        amount = _weight_number(weights["boundary"], f"{path}.weights.boundary")
        for edge in bm.edges:
            if len(edge.link_faces) == 1:
                _mark(preserve, edge.verts, amount)
    if "features" in weights:
        amount = _weight_number(weights["features"], f"{path}.weights.features")
        for edge in bm.edges:
            if _edge_angle_deg(edge) >= 30.0:
                _mark(preserve, edge.verts, amount)
    if "uv_seams" in weights:
        amount = _weight_number(weights["uv_seams"], f"{path}.weights.uv_seams")
        uv_layer = bm.loops.layers.uv.active if bm.loops.layers.uv else None
        for edge in bm.edges:
            seam = bool(edge.seam)
            if not seam and uv_layer is not None:
                seen: dict[int, tuple] = {}
                for loop in edge.link_loops:
                    uv = (round(float(loop[uv_layer].uv[0]), 5), round(float(loop[uv_layer].uv[1]), 5))
                    previous = seen.get(loop.vert.index)
                    if previous is not None and previous != uv:
                        seam = True
                        break
                    seen[loop.vert.index] = uv
            if seam:
                _mark(preserve, edge.verts, amount)
    if "silhouette" in weights:
        amount = _weight_number(weights["silhouette"], f"{path}.weights.silhouette")
        for vert in bm.verts:
            neighbours = [edge.other_vert(vert).co for edge in vert.link_edges]
            if not neighbours:
                continue
            for axis in range(3):
                coords = [float(point[axis]) for point in neighbours]
                value = float(vert.co[axis])
                if value >= max(coords) - 1e-9 or value <= min(coords) + 1e-9:
                    preserve[vert.index] = max(float(preserve[vert.index]), amount)
                    break
    if "curvature" in weights:
        amount = _weight_number(weights["curvature"], f"{path}.weights.curvature")
        lengths = [edge.calc_length() for edge in bm.edges]
        mean_edge = float(sum(lengths) / len(lengths)) if lengths else 1.0
        mean_edge = max(mean_edge, 1e-12)
        for vert in bm.verts:
            neighbours = [edge.other_vert(vert).co for edge in vert.link_edges]
            if len(neighbours) < 2:
                continue
            stacked = np.array([(float(point.x), float(point.y), float(point.z)) for point in neighbours])
            center_np = stacked.mean(axis=0)
            here = np.array((float(vert.co.x), float(vert.co.y), float(vert.co.z)))
            dist = float(np.linalg.norm(here - center_np))
            preserve[vert.index] = max(float(preserve[vert.index]), amount * min(1.0, dist / mean_edge))
    if "mask" in weights:
        name = weights["mask"]
        if not isinstance(name, str) or not name:
            raise RepairError("INVALID_PARAM", "weights.mask must be a vertex group name.", f"{path}.weights.mask", {})
        group = obj.vertex_groups.get(name) if obj is not None else None
        if group is None:
            names = [item.name for item in obj.vertex_groups] if obj is not None else []
            raise RepairError(
                "INVALID_PARAM",
                f"mask vertex group {name!r} was not found. Groups: {names}.",
                f"{path}.weights.mask",
                {"vertex_groups": names},
            )
        if len(obj.data.vertices) != count:
            raise RepairError(
                "INVALID_PARAM",
                "weights.mask does not match the current vertex count.",
                f"{path}.weights.mask",
                {"vertices": count, "group_vertices": len(obj.data.vertices)},
            )
        for index in range(count):
            try:
                preserve[index] = max(float(preserve[index]), float(group.weight(index)))
            except RuntimeError:
                pass
    preserve = np.clip(preserve, 0.0, 1.0)
    return 1.0 - preserve


def _planar_merge(bm, angle_deg: float) -> int:
    import bmesh

    limit = math.radians(float(angle_deg))
    chosen = []
    bm.normal_update()
    for edge in bm.edges:
        faces = edge.link_faces
        if len(faces) != 2:
            continue
        dot = max(-1.0, min(1.0, float(faces[0].normal.dot(faces[1].normal))))
        if math.acos(dot) <= limit:
            chosen.append(edge)
    if not chosen:
        return 0
    bmesh.ops.dissolve_edges(bm, edges=chosen, use_verts=False)
    return len(chosen)


def _assign_guard_group(obj, weights: np.ndarray) -> str:
    """Write decimate weights in one pass. A missing entry is never collapsed, so zeros stay unset."""
    existing = obj.vertex_groups.get(_GUARD_GROUP)
    if existing is not None:
        obj.vertex_groups.remove(existing)
    group = obj.vertex_groups.new(name=_GUARD_GROUP)
    if len(weights) == 0:
        return _GUARD_GROUP
    if float(np.min(weights)) >= 0.999:
        group.assign_uniform(1.0)
        return _GUARD_GROUP
    stored = np.array(weights, dtype=np.float32, copy=True)
    np.clip(stored, 0.0, 1.0, out=stored)
    stored[stored <= np.float32(1e-8)] = np.float32(0.0)
    group.assign_weights(np.ascontiguousarray(stored))
    return _GUARD_GROUP


def _drop_guard_group(obj) -> None:
    if obj is None:
        return
    group = obj.vertex_groups.get(_GUARD_GROUP)
    if group is not None:
        obj.vertex_groups.remove(group)


def _drop_decimate_modifier(obj) -> None:
    if obj is None:
        return
    for name in [mod.name for mod in obj.modifiers if mod.name == "BlinderDecimate"]:
        obj.modifiers.remove(obj.modifiers[name])


def _restore_mesh(obj, snapshot):
    import blinder

    stale = obj.data
    obj.data = snapshot.copy()
    if stale is not None and stale is not snapshot and getattr(stale, "users", 1) == 0:
        blinder.data.meshes.remove(stale)


def _decimate_limits(spec: dict, ctx: dict, diagonal: float, path: str) -> tuple[float, float]:
    guards = ctx["guards"]
    limit = None
    if spec.get("error_budget") is not None:
        limit = _positive(spec.get("error_budget"), f"{path}.error_budget", allow_zero=False)
    if guards["max_hausdorff_m"] is not None:
        other = guards["max_hausdorff_m"]
        limit = other if limit is None else min(limit, other)
    if guards["max_hausdorff_rel"] is not None:
        other = float(guards["max_hausdorff_rel"]) * float(diagonal)
        limit = other if limit is None else min(limit, other)
    if limit is None:
        limit = 0.005 * float(diagonal) if diagonal > 0.0 else 1e-6
    if limit <= 0.0:
        limit = 1e-6
    if guards["silhouette_min"] is None:
        silhouette = 0.995
    else:
        silhouette = float(guards["silhouette_min"])
    return float(limit), silhouette


def _step_decimate(bm, spec, path, ctx):
    from ..optimize import _apply_decimate_modifier

    _step_keys(spec, ("target_tris", "ratio", "error_budget", "weights", "planar_merge_deg", "quality"), path)
    has_target = "target_tris" in spec and spec.get("target_tris") is not None
    has_ratio = "ratio" in spec and spec.get("ratio") is not None
    if has_target == has_ratio:
        raise RepairError(
            "INVALID_PARAM",
            "decimate requires exactly one of target_tris or ratio.",
            path,
            {"valid_keys": ["target_tris", "ratio"]},
        )
    quality = spec.get("quality", "balanced")
    if quality not in _DECIMATE_RETRIES:
        raise RepairError(
            "INVALID_PARAM",
            f"quality must be one of {list(_DECIMATE_RETRIES)}.",
            f"{path}.quality",
            {"valid": list(_DECIMATE_RETRIES)},
        )
    retries = _DECIMATE_RETRIES[quality]
    if "planar_merge_deg" in spec and spec.get("planar_merge_deg") is not None:
        angle = _positive(spec.get("planar_merge_deg"), f"{path}.planar_merge_deg", allow_zero=True)
        if angle > 180.0:
            raise RepairError("INVALID_PARAM", "planar_merge_deg must be from 0 to 180.", f"{path}.planar_merge_deg", {})
        _planar_merge(bm, angle)
    positions, starts, totals, loops = _arrays(bm)
    triangle_count = int(sum(max(int(total) - 2, 0) for total in totals.tolist())) if len(totals) else 0
    if triangle_count < 1:
        raise RepairError("INVALID_MESH", "decimate needs at least one triangle.", path, {})
    if has_target:
        target = spec.get("target_tris")
        if isinstance(target, bool) or not isinstance(target, int) or target < 1:
            raise RepairError("INVALID_PARAM", "target_tris must be an integer >= 1.", f"{path}.target_tris", {})
        requested = min(1.0, max(1e-4, float(target) / float(triangle_count)))
    else:
        ratio = spec.get("ratio")
        if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or not math.isfinite(ratio):
            raise RepairError("INVALID_PARAM", "ratio must be a finite number in (0, 1].", f"{path}.ratio", {})
        if not 0.0 < float(ratio) <= 1.0:
            raise RepairError("INVALID_PARAM", "ratio must be in (0, 1].", f"{path}.ratio", {})
        requested = float(ratio)
    matrix = ctx["matrix_world"]
    before_world, before_tris = _fan_surface(positions, starts, totals, loops, matrix)
    diagonal = float(np.linalg.norm(before_world.max(axis=0) - before_world.min(axis=0))) if len(before_world) else 0.0
    limit, silhouette_min = _decimate_limits(spec, ctx, diagonal, path)
    weights = _collapse_weights(bm, spec, path, ctx.get("object"))
    if len(weights) != len(bm.verts):
        raise RepairError("INTERNAL", "Decimate weights do not match the vertex count.", path, {})

    import blinder

    mesh_temp = blinder.data.meshes.new("_blinder_repair_decimate")
    obj_temp = None
    snapshot = None
    attempts = []
    accepted = None
    try:
        bm.to_mesh(mesh_temp)
        mesh_temp.update()
        obj_temp = blinder.data.objects.new(mesh_temp.name, mesh_temp)
        blinder.context.scene.collection.objects.link(obj_temp)
        snapshot = mesh_temp.copy()
        current = requested
        for attempt_index in range(retries + 1):
            _restore_mesh(obj_temp, snapshot)
            group_name = None
            try:
                group_name = _assign_guard_group(obj_temp, weights)
                if current < 1.0 - 1e-9:
                    _apply_decimate_modifier(
                        obj_temp,
                        mode="COLLAPSE",
                        ratio=float(current),
                        triangulate=False,
                        vertex_group=group_name,
                        vertex_group_factor=1.0,
                    )
            except RepairError:
                raise
            except Exception as exc:
                attempts.append({
                    "ratio": float(current),
                    "within_budget": False,
                    "error": str(exc),
                })
                if attempt_index == retries:
                    break
                ctx["tripped"].append({
                    "guard": "decimate",
                    "step": ctx.get("step_index"),
                    "detail": f"ratio {current:.6g} failed: {exc}",
                    "action": "retried",
                })
                current = 0.5 * (current + 1.0)
                continue
            finally:
                _drop_guard_group(obj_temp)
                _drop_decimate_modifier(obj_temp)
            world, tris = _surface_from_mesh(obj_temp.data, matrix)
            if len(world) == 0 or len(tris) == 0:
                hausdorff = 1e9
                iou = 0.0
                triangles_now = 0
            elif current >= 1.0 - 1e-9:
                hausdorff = 0.0
                iou = 1.0
                obj_temp.data.calc_loop_triangles()
                triangles_now = len(obj_temp.data.loop_triangles)
            else:
                hausdorff = _hausdorff_m(before_world, before_tris, world, tris)
                iou = _silhouette_iou(before_world, before_tris, world, tris)
                obj_temp.data.calc_loop_triangles()
                triangles_now = len(obj_temp.data.loop_triangles)
            if not math.isfinite(hausdorff):
                hausdorff = 1e9
            within = hausdorff <= limit * (1.0 + 1e-6) + 1e-12 and iou + 1e-6 >= silhouette_min
            attempts.append({
                "ratio": float(current),
                "triangles": int(triangles_now),
                "hausdorff_m": float(hausdorff),
                "silhouette_iou": float(iou),
                "within_budget": bool(within),
            })
            if within:
                accepted = (float(current), float(hausdorff), float(iou), int(triangles_now))
                break
            if attempt_index == retries:
                break
            missed = []
            if hausdorff > limit:
                missed.append(f"Hausdorff {hausdorff:.6g} m exceeds {limit:.6g} m")
            if iou + 1e-6 < silhouette_min:
                missed.append(f"silhouette IoU {iou:.6g} is below {silhouette_min:.6g}")
            ctx["tripped"].append({
                "guard": "error_budget" if hausdorff > limit else "silhouette",
                "step": ctx.get("step_index"),
                "detail": f"ratio {current:.6g}: " + "; ".join(missed) + ". Bisecting the ratio upward.",
                "action": "retried",
            })
            current = 0.5 * (float(current) + 1.0)
        if accepted is None:
            best_h = min((item.get("hausdorff_m", 1e9) for item in attempts), default=1e9)
            best_iou = max((item.get("silhouette_iou", 0.0) for item in attempts), default=0.0)
            raise RepairError(
                "GUARD_ABORT",
                "decimate could not meet the Hausdorff or silhouette budget. The mesh was not changed. "
                f"Limit {limit:.6g} m, silhouette min {silhouette_min:.6g}, "
                f"best Hausdorff {best_h:.6g} m, best IoU {best_iou:.6g}.",
                path,
                {
                    "attempts": attempts,
                    "hausdorff_limit_m": float(limit),
                    "silhouette_min": float(silhouette_min),
                    "best_hausdorff_m": float(best_h),
                    "best_silhouette_iou": float(best_iou),
                },
            )
        bm.clear()
        bm.from_mesh(obj_temp.data)
    finally:
        if obj_temp is not None:
            _drop_guard_group(obj_temp)
            _drop_decimate_modifier(obj_temp)
            live = obj_temp.data
            blinder.data.objects.remove(obj_temp, do_unlink=True)
            if live is not None and getattr(live, "users", 1) == 0:
                blinder.data.meshes.remove(live)
        elif getattr(mesh_temp, "users", 1) == 0:
            blinder.data.meshes.remove(mesh_temp)
        if snapshot is not None and getattr(snapshot, "users", 1) == 0:
            blinder.data.meshes.remove(snapshot)
    final_ratio, hausdorff, iou, triangles_now = accepted
    after_faces = len(bm.faces)
    after_verts = len(bm.verts)
    before_faces = int(len(totals))
    before_verts = int(positions.shape[0])
    return {
        "verts_removed": max(0, before_verts - after_verts),
        "faces_removed": max(0, before_faces - after_faces),
        "target_tris": int(spec["target_tris"]) if has_target else None,
        "ratio": float(final_ratio),
        "hausdorff_m": float(hausdorff),
        "silhouette_iou": float(iou),
    }, {
        "method": "collapse",
        "attempts": attempts,
        "hausdorff_limit_m": float(limit),
        "silhouette_min": float(silhouette_min),
        "triangles": int(triangles_now),
    }


def _replace_bmesh(bm, positions: np.ndarray, faces: list) -> None:
    bm.clear()
    for point in positions:
        bm.verts.new((float(point[0]), float(point[1]), float(point[2])))
    bm.verts.ensure_lookup_table()
    for face in faces:
        try:
            bm.faces.new([bm.verts[int(index)] for index in face])
        except (ValueError, IndexError):
            continue
    bm.normal_update()


def _step_self_intersections(bm, spec, path, ctx):
    _step_keys(spec, ("method", "voxel"), path)
    method = spec.get("method", "local_retriangulate")
    if method not in ("local_retriangulate", "remove_and_fill", "voxel_resolve"):
        raise RepairError(
            "INVALID_PARAM",
            f"fix_self_intersections method {method!r} is not local_retriangulate, remove_and_fill, or voxel_resolve.",
            f"{path}.method",
            {"valid": ["local_retriangulate", "remove_and_fill", "voxel_resolve"]},
        )
    if "voxel" in spec and method != "voxel_resolve":
        raise RepairError(
            "INVALID_PARAM",
            "voxel is only used by voxel_resolve.",
            f"{path}.voxel",
            {"valid": ["voxel_resolve"]},
        )
    if method == "voxel_resolve":
        return _resolve_voxel(bm, spec, path, ctx)
    if method == "remove_and_fill":
        return _remove_and_fill(bm, spec, path, ctx)
    from .selfx import SelfXError, fix_local, intersect_report
    from ..sculpt.mesh import fan_triangles, signed_volume

    positions, starts, totals, loops = _arrays(bm)
    faces = []
    bm.faces.ensure_lookup_table()
    for face in bm.faces:
        faces.append(tuple(vert.index for vert in face.verts))
    try:
        new_positions, new_faces, report = fix_local(positions, faces, ctx["matrix_world"])
    except SelfXError as exc:
        raise RepairError(exc.code, exc.message, path, exc.details) from exc
    _replace_bmesh(bm, new_positions, new_faces)
    if int(report["pairs_after"]) > 0 and bm.verts:
        import bmesh

        bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-6)
        positions, starts, totals, loops = _arrays(bm)
        world = _to_world(positions, ctx["matrix_world"])
        triangles = fan_triangles(starts, totals, loops) if len(totals) else np.zeros((0, 3), dtype=np.int32)
        counted = intersect_report(world, triangles, mode="exact", max_pairs=1000000, ignore_adjacent=True)
        report["pairs_after"] = int(counted["pairs"])
        report["intersections_fixed"] = int(report["pairs_before"]) - int(counted["pairs"])
        volume_after = float(signed_volume(world, triangles))
        report["volume_after_m3"] = volume_after
        report["volume_delta_m3"] = float(volume_after - report["volume_before_m3"])
        if report["volume_before_m3"] != 0.0:
            report["volume_delta_pct"] = 100.0 * report["volume_delta_m3"] / float(report["volume_before_m3"])
        else:
            report["volume_delta_pct"] = 0.0
        if report["pairs_after"] == 0:
            report.pop("warning", None)
    warning = report.get("warning")
    if warning:
        ctx["warnings"].append(warning)
    limit = ctx["guards"].get("max_volume_change_pct")
    if limit is not None and abs(float(report["volume_delta_pct"])) > float(limit):
        raise RepairError(
            "GUARD_ABORT",
            f"Volume changed by {report['volume_delta_pct']:.6g} percent, past {limit}.",
            path,
            {"volume_delta_pct": float(report["volume_delta_pct"]), "max_volume_change_pct": float(limit)},
        )
    faces_now = len(bm.faces)
    return {
        "intersections_fixed": int(report["intersections_fixed"]),
        "faces_removed": max(0, len(faces) - faces_now),
        "faces_added": max(0, faces_now - len(faces)),
    }, {
        "method": "local_retriangulate",
        "pairs_before": int(report["pairs_before"]),
        "pairs_after": int(report["pairs_after"]),
        "volume_before_m3": float(report["volume_before_m3"]),
        "volume_after_m3": float(report["volume_after_m3"]),
        "volume_delta_m3": float(report["volume_delta_m3"]),
        "volume_delta_pct": float(report["volume_delta_pct"]),
        "components_rebuilt": int(report["components_rebuilt"]),
        "components_kept": int(report["components_kept"]),
        "solver": report.get("solver"),
    }


def _triangle_face_ids(totals) -> np.ndarray:
    ids = []
    for face_index, total in enumerate(np.asarray(totals, dtype=np.int32).tolist()):
        count = int(total)
        if count < 3:
            continue
        ids.extend([face_index] * (count - 2))
    return np.asarray(ids, dtype=np.int32)


def _intersection_pairs(bm, matrix_world) -> tuple[int, list, np.ndarray, np.ndarray]:
    from .selfx import _overlap
    from ..sculpt.mesh import fan_triangles

    positions, starts, totals, loops = _arrays(bm)
    world = _to_world(positions, matrix_world)
    triangles = fan_triangles(starts, totals, loops) if len(totals) else np.zeros((0, 3), dtype=np.int32)
    collected: list = []
    pairs, _faces, _truncated = _overlap(
        world,
        triangles,
        max_pairs=1000000,
        ignore_adjacent=True,
        subset=None,
        collect=collected,
    )
    return int(pairs), collected, triangles, _triangle_face_ids(totals)


def _remove_and_fill(bm, spec, path, ctx):
    import bmesh

    from ..sculpt.mesh import signed_volume

    pairs_before, collected, triangles, face_ids = _intersection_pairs(bm, ctx["matrix_world"])
    world_before, _tris = _fan_surface(*_arrays(bm), ctx["matrix_world"])
    volume_before = float(signed_volume(world_before, triangles)) if len(triangles) else 0.0
    doomed_faces = set()
    for left, right in collected:
        if 0 <= int(left) < len(face_ids):
            doomed_faces.add(int(face_ids[int(left)]))
        if 0 <= int(right) < len(face_ids):
            doomed_faces.add(int(face_ids[int(right)]))
    bm.faces.ensure_lookup_table()
    doomed = [bm.faces[index] for index in sorted(doomed_faces) if index < len(bm.faces)]
    faces_before = len(bm.faces)
    if doomed:
        bmesh.ops.delete(bm, geom=doomed, context="FACES")
    loops, _items, _positions = _loops_with_ids(bm)
    filled = 0
    bm.verts.ensure_lookup_table()
    for loop in loops:
        if not _boundary_loop_ok(bm, loop):
            continue
        outcome = _fill_one_harmonic(bm, loop, 2, ctx.get("max_displacement_m"), ctx)
        if not outcome.get("skipped"):
            filled += 1
        bm.verts.ensure_lookup_table()
    pairs_after, _collected, triangles_after, _ids = _intersection_pairs(bm, ctx["matrix_world"])
    world_after, _ = _fan_surface(*_arrays(bm), ctx["matrix_world"])
    volume_after = float(signed_volume(world_after, triangles_after)) if len(triangles_after) else 0.0
    delta = volume_after - volume_before
    pct = 0.0 if volume_before == 0.0 else 100.0 * delta / volume_before
    limit = ctx["guards"].get("max_volume_change_pct")
    if limit is not None and abs(pct) > float(limit):
        raise RepairError(
            "GUARD_ABORT",
            f"Volume changed by {pct:.6g} percent, past {limit}.",
            path,
            {"volume_delta_pct": float(pct), "max_volume_change_pct": float(limit)},
        )
    if pairs_after > 0:
        ctx["warnings"].append({
            "code": "SELF_INTERSECTION_REMAINS",
            "message": f"{pairs_after} intersecting pairs remain after remove_and_fill.",
            "path": path,
        })
    faces_now = len(bm.faces)
    return {
        "intersections_fixed": max(0, pairs_before - pairs_after),
        "faces_removed": max(0, faces_before - faces_now),
        "faces_added": max(0, faces_now - faces_before),
        "holes_filled": filled,
    }, {
        "method": "remove_and_fill",
        "pairs_before": int(pairs_before),
        "pairs_after": int(pairs_after),
        "faces_deleted": len(doomed),
        "holes_filled": filled,
        "volume_before_m3": volume_before,
        "volume_after_m3": volume_after,
        "volume_delta_m3": delta,
        "volume_delta_pct": pct,
    }


def _resolve_voxel(bm, spec, path, ctx):
    from ..optimize import remesh_voxel
    from ..sculpt.mesh import signed_volume

    positions, *_ = _arrays(bm)
    diag = _diagonal(positions)
    default_size = 0.05 if diag <= 0.0 else max(diag / 64.0, 1e-4)
    voxel_size = _positive(spec.get("voxel"), f"{path}.voxel", default_size, allow_zero=False)
    pairs_before, _collected, triangles, _ids = _intersection_pairs(bm, ctx["matrix_world"])
    world_before = _to_world(positions, ctx["matrix_world"])
    volume_before = float(signed_volume(world_before, triangles)) if len(triangles) else 0.0
    before = _counts(bm)

    def run(obj):
        remesh_voxel(
            obj,
            voxel_size=float(voxel_size),
            adaptivity=0.0,
            smooth_normals=True,
            project_uvs=False,
        )

    try:
        _bmesh_via_temp(bm, "_blinder_repair_voxel_resolve", run)
    except (ValueError, RuntimeError, TypeError) as exc:
        raise RepairError("MESH_OP_FAILED", f"voxel_resolve stopped: {exc}. Nothing was written.", path, {}) from exc
    pairs_after, _c, triangles_after, _i = _intersection_pairs(bm, ctx["matrix_world"])
    positions_after, *_rest = _arrays(bm)
    world_after = _to_world(positions_after, ctx["matrix_world"])
    volume_after = float(signed_volume(world_after, triangles_after)) if len(triangles_after) else 0.0
    delta = volume_after - volume_before
    pct = 0.0 if volume_before == 0.0 else 100.0 * delta / volume_before
    after = _counts(bm)
    return {
        "intersections_fixed": max(0, pairs_before - pairs_after),
        "verts_removed": max(0, before["verts"] - after["verts"]),
        "faces_removed": max(0, before["faces"] - after["faces"]),
        "faces_added": max(0, after["faces"] - before["faces"]),
    }, {
        "method": "voxel_resolve",
        "voxel": float(voxel_size),
        "pairs_before": int(pairs_before),
        "pairs_after": int(pairs_after),
        "volume_before_m3": volume_before,
        "volume_after_m3": volume_after,
        "volume_delta_m3": delta,
        "volume_delta_pct": pct,
    }


def _mesh_arrays(positions: np.ndarray, triangles: np.ndarray):
    from ..sculpt.mesh import MeshArrays, _build_adjacency, bbox_of

    offsets, neighbors, lengths, closed = _build_adjacency(positions, triangles)
    low, high, diagonal = bbox_of(positions)
    mean_edge = float(lengths.mean()) if len(lengths) else 0.0
    return MeshArrays(
        positions=np.asarray(positions, dtype=np.float64),
        triangles=triangles,
        offsets=offsets,
        neighbors=neighbors,
        edge_lengths=lengths,
        closed=bool(closed) and len(triangles) > 0,
        mean_edge_m=mean_edge,
        bbox_min=low,
        bbox_max=high,
        diagonal_m=diagonal,
    )


def _feature_weights(bm, angle_deg: float) -> np.ndarray:
    weights = np.ones(len(bm.verts), dtype=np.float64)
    bm.normal_update()
    for edge in bm.edges:
        if _edge_angle_deg(edge) >= angle_deg:
            for vert in edge.verts:
                weights[vert.index] = 0.0
    return weights


def _step_denoise(bm, spec, path, ctx):
    _step_keys(spec, ("method", "strength", "scale", "preserve_features_deg", "region"), path)
    method = spec.get("method", "frequency_split")
    if method != "frequency_split":
        raise RepairError(
            "INVALID_PARAM",
            f"denoise method {method!r} is not implemented. denoise calls sculpt detail_smooth (frequency_split).",
            f"{path}.method",
            {"valid": ["frequency_split"]},
        )
    strength = spec.get("strength", 1.0)
    if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not math.isfinite(float(strength)):
        raise RepairError("INVALID_PARAM", "strength must be a finite number from 0 to 1.", f"{path}.strength", {})
    if not 0.0 <= float(strength) <= 1.0:
        raise RepairError("INVALID_PARAM", "strength must be from 0 to 1.", f"{path}.strength", {})
    preserve = spec.get("preserve_features_deg")
    if preserve is not None:
        preserve = _positive(preserve, f"{path}.preserve_features_deg", allow_zero=False)
        if preserve > 180.0:
            raise RepairError(
                "INVALID_PARAM",
                "preserve_features_deg must be from 0 to 180.",
                f"{path}.preserve_features_deg",
                {},
            )
    positions, starts, totals, loops = _arrays(bm)
    from ..sculpt.mesh import fan_triangles
    from ..sculpt.ops import apply_op
    from ..sculpt.regions import InputError

    triangles = fan_triangles(starts, totals, loops) if len(totals) else np.zeros((0, 3), dtype=np.int32)
    mesh = _mesh_arrays(positions, triangles)
    if "scale" in spec and spec.get("scale") is not None:
        scale = _positive(spec.get("scale"), f"{path}.scale", allow_zero=False)
    elif mesh.mean_edge_m > 0.0:
        scale = float(mesh.mean_edge_m)
    else:
        scale = 0.0
    weights = np.ones(len(positions), dtype=np.float64)
    region = spec.get("region")
    if region is not None:
        try:
            from ..sculpt.regions import evaluate

            weights = np.asarray(
                evaluate(region, mesh, ctx.get("object"), float(mesh.diagonal_m), f"{path}.region"),
                dtype=np.float64,
            )
        except InputError as exc:
            raise RepairError(exc.code, exc.message, exc.path, exc.details) from exc
    if preserve is not None:
        weights = weights * _feature_weights(bm, preserve)
    # The low-pass replaces a boundary vertex with its neighbour average, which
    # walks a grid corner inward. Hold every boundary vertex so only interior
    # detail moves.
    bm.edges.ensure_lookup_table()
    for edge in bm.edges:
        if len(edge.link_faces) != 1:
            continue
        for vert in edge.verts:
            index = int(vert.index)
            if 0 <= index < len(weights):
                weights[index] = 0.0
    try:
        new_positions, warning, _info = apply_op(
            {
                "op": "detail_smooth",
                "method": "frequency_split",
                "cutoff": float(scale),
                "strength": float(strength),
            },
            positions,
            mesh,
            weights,
            path,
        )
    except InputError as exc:
        raise RepairError(exc.code, exc.message, exc.path, exc.details) from exc
    new_positions = np.asarray(new_positions, dtype=np.float64)
    if new_positions.shape != positions.shape:
        raise RepairError("INTERNAL", "detail_smooth changed the vertex count.", path, {})
    if warning:
        ctx["warnings"].append(warning)
    bm.verts.ensure_lookup_table()
    for vert, point in zip(bm.verts, new_positions):
        vert.co = (float(point[0]), float(point[1]), float(point[2]))
    delta = np.linalg.norm(new_positions - positions, axis=1) if len(positions) else np.zeros(0)
    moved = int(np.count_nonzero(delta > 1e-12)) if len(delta) else 0
    return {
        "verts_moved": moved,
    }, {
        "method": "frequency_split",
        "kernel": "detail_smooth",
        "scale_m": float(scale),
        "strength": float(strength),
        "max_move_m": float(delta.max()) if len(delta) else 0.0,
    }


def _drop_temp_object(obj_temp, mesh_temp, snapshot=None) -> None:
    import blinder

    if obj_temp is not None:
        live = obj_temp.data
        blinder.data.objects.remove(obj_temp, do_unlink=True)
        if live is not None and getattr(live, "users", 1) == 0:
            blinder.data.meshes.remove(live)
    elif mesh_temp is not None and getattr(mesh_temp, "users", 1) == 0:
        blinder.data.meshes.remove(mesh_temp)
    if snapshot is not None and getattr(snapshot, "users", 1) == 0:
        blinder.data.meshes.remove(snapshot)


def _bmesh_via_temp(bm, name: str, runner):
    """Write ``bm`` onto a temporary object, run ``runner(obj)``, read the mesh back."""
    import blinder

    mesh_temp = blinder.data.meshes.new(name)
    obj_temp = None
    try:
        bm.to_mesh(mesh_temp)
        mesh_temp.update()
        obj_temp = blinder.data.objects.new(mesh_temp.name, mesh_temp)
        blinder.context.scene.collection.objects.link(obj_temp)
        runner(obj_temp)
        bm.clear()
        bm.from_mesh(obj_temp.data)
        bm.normal_update()
    finally:
        _drop_temp_object(obj_temp, mesh_temp)


def _ray_hits(tree, origin, direction, limit: int = 64) -> int:
    from mathutils import Vector

    start = Vector(origin)
    heading = Vector(direction)
    if heading.length < 1e-18:
        return 0
    heading.normalize()
    hits = 0
    cursor = start
    for _ in range(limit):
        found = tree.ray_cast(cursor, heading)
        if found is None or found[0] is None:
            break
        hits += 1
        cursor = found[0] + heading * 1e-7
    return hits


def _point_inside(tree, point) -> bool:
    return _ray_hits(tree, point, (1.0, 0.0, 0.0)) % 2 == 1


def _step_remove_internal(bm, spec, path, ctx):
    import bmesh
    from mathutils.bvhtree import BVHTree

    _step_keys(spec, (), path)
    faces_before = len(bm.faces)
    bm.faces.ensure_lookup_table()
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    seen: dict[tuple, object] = {}
    duplicates = []
    for face in bm.faces:
        key = tuple(sorted(vert.index for vert in face.verts))
        previous = seen.get(key)
        if previous is None:
            seen[key] = face
        else:
            duplicates.append(face)
    removed_dup = 0
    if duplicates:
        candidates = {vert for face in duplicates for vert in face.verts}
        bmesh.ops.delete(bm, geom=duplicates, context="FACES_ONLY")
        _drop_orphans(bm, candidates)
        removed_dup = len(duplicates)
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    closed = bool(bm.edges) and all(len(edge.link_faces) == 2 for edge in bm.edges)
    removed_internal = 0
    if bm.faces:
        positions, starts, totals, loops = _arrays(bm)
        from ..sculpt.mesh import fan_triangles

        triangles = fan_triangles(starts, totals, loops) if len(totals) else np.zeros((0, 3), dtype=np.int32)
        if len(triangles):
            tree = BVHTree.FromPolygons(positions.tolist(), triangles.tolist(), all_triangles=True)
            diag = _diagonal(positions)
            offset = max(1e-6 * diag, 1e-8)
            doomed = []
            for face in bm.faces:
                if not face.is_valid:
                    continue
                centre = face.calc_center_median()
                normal = face.normal
                if normal.length < 1e-18:
                    continue
                step = normal.normalized() * offset
                plus = centre + step
                minus = centre - step
                if _point_inside(tree, (plus.x, plus.y, plus.z)) and _point_inside(
                    tree, (minus.x, minus.y, minus.z)
                ):
                    doomed.append(face)
            if doomed:
                candidates = {vert for face in doomed for vert in face.verts}
                bmesh.ops.delete(bm, geom=doomed, context="FACES_ONLY")
                _drop_orphans(bm, candidates)
                removed_internal = len(doomed)
    return {
        "faces_removed": faces_before - len(bm.faces),
        "duplicate_faces_removed": removed_dup,
        "internal_faces_removed": removed_internal,
    }, {"closed": closed}


def _step_close_shell(bm, spec, path, ctx):
    import bmesh

    _step_keys(spec, ("method", "sides"), path)
    method = spec.get("method", "flat")
    if method not in ("flat", "harmonic"):
        raise RepairError(
            "INVALID_PARAM",
            "close_shell method must be flat or harmonic.",
            f"{path}.method",
            {"valid": ["flat", "harmonic"]},
        )
    loops, items, _positions = _loops_with_ids(bm)
    filled = 0
    skipped = []
    faces_before = len(bm.faces)
    bm.verts.ensure_lookup_table()
    for index, loop in enumerate(loops):
        if not _boundary_loop_ok(bm, loop):
            skipped.append({"hole": index, "edges": len(loop), "reason": "not_boundary"})
            continue
        try:
            if method == "flat":
                edges = [
                    bm.edges.get((bm.verts[loop[i]], bm.verts[loop[(i + 1) % len(loop)]]))
                    for i in range(len(loop))
                ]
                bmesh.ops.holes_fill(bm, edges=edges, sides=len(loop))
            else:
                outcome = _fill_one_harmonic(bm, loop, 2, ctx.get("max_displacement_m"), ctx)
                if outcome.get("skipped"):
                    skipped.append({
                        "hole": index,
                        "edges": len(loop),
                        "reason": outcome.get("reason", "existing_face"),
                    })
                    continue
            filled += 1
        except ValueError as exc:
            skipped.append({"hole": index, "edges": len(loop), "reason": "face_exists", "detail": str(exc)})
        bm.verts.ensure_lookup_table()
    remaining = sum(1 for edge in bm.edges if len(edge.link_faces) == 1)
    return {
        "holes_filled": filled,
        "holes_skipped": len(skipped),
        "faces_added": len(bm.faces) - faces_before,
        "boundary_edges_after": remaining,
    }, {"method": method, "skipped": skipped, "holes": len(items)}


def _step_recenter(bm, spec, path, ctx):
    _step_keys(spec, ("mode",), path)
    mode = spec.get("mode", "ground")
    if mode not in ("ground", "centroid"):
        raise RepairError(
            "INVALID_PARAM",
            "recenter mode must be ground or centroid.",
            f"{path}.mode",
            {"valid": ["ground", "centroid"]},
        )
    if not bm.verts:
        return {"verts_moved": 0}, {"mode": mode, "translation": [0.0, 0.0, 0.0]}
    positions, *_ = _arrays(bm)
    if mode == "centroid":
        delta = -positions.mean(axis=0)
    else:
        centre_xy = 0.5 * (positions[:, :2].min(axis=0) + positions[:, :2].max(axis=0))
        delta = np.array([-centre_xy[0], -centre_xy[1], -float(positions[:, 2].min())], dtype=np.float64)
    moved = 0
    bm.verts.ensure_lookup_table()
    for vert in bm.verts:
        vert.co = (
            float(vert.co.x + delta[0]),
            float(vert.co.y + delta[1]),
            float(vert.co.z + delta[2]),
        )
        moved += 1
    return {"verts_moved": moved}, {
        "mode": mode,
        "translation": [float(delta[0]), float(delta[1]), float(delta[2])],
    }


def _step_triangulate(bm, spec, path, ctx):
    import bmesh

    _step_keys(spec, ("quad_method", "ngon_method"), path)
    quad_method = spec.get("quad_method", "BEAUTY")
    ngon_method = spec.get("ngon_method", "BEAUTY")
    if quad_method not in ("BEAUTY", "FIXED", "ALTERNATE", "SHORT_EDGE", "LONG_EDGE"):
        raise RepairError(
            "INVALID_PARAM",
            "quad_method must be BEAUTY, FIXED, ALTERNATE, SHORT_EDGE, or LONG_EDGE.",
            f"{path}.quad_method",
            {"valid": ["BEAUTY", "FIXED", "ALTERNATE", "SHORT_EDGE", "LONG_EDGE"]},
        )
    if ngon_method not in ("BEAUTY", "EAR_CLIP"):
        raise RepairError(
            "INVALID_PARAM",
            "ngon_method must be BEAUTY or EAR_CLIP.",
            f"{path}.ngon_method",
            {"valid": ["BEAUTY", "EAR_CLIP"]},
        )
    faces_before = len(bm.faces)
    ngons = sum(1 for face in bm.faces if len(face.verts) > 3)
    if bm.faces:
        bmesh.ops.triangulate(bm, faces=list(bm.faces), quad_method=quad_method, ngon_method=ngon_method)
    return {
        "faces_added": max(0, len(bm.faces) - faces_before),
        "ngons_split": ngons,
    }, {"quad_method": quad_method, "ngon_method": ngon_method}


def _step_quadify(bm, spec, path, ctx):
    import bmesh

    _step_keys(spec, ("max_face_angle_deg", "max_shape_angle_deg"), path)
    face_deg = spec.get("max_face_angle_deg", 40.0)
    shape_deg = spec.get("max_shape_angle_deg", 40.0)
    face_deg = _positive(face_deg, f"{path}.max_face_angle_deg", 40.0, allow_zero=True)
    shape_deg = _positive(shape_deg, f"{path}.max_shape_angle_deg", 40.0, allow_zero=True)
    if face_deg > 180.0 or shape_deg > 180.0:
        raise RepairError("INVALID_PARAM", "quadify angles must be from 0 to 180.", path, {})
    faces_before = len(bm.faces)
    tris_before = sum(1 for face in bm.faces if len(face.verts) == 3)
    if bm.faces:
        bmesh.ops.join_triangles(
            bm,
            faces=list(bm.faces),
            angle_face_threshold=math.radians(float(face_deg)),
            angle_shape_threshold=math.radians(float(shape_deg)),
        )
    tris_after = sum(1 for face in bm.faces if len(face.verts) == 3)
    return {
        "faces_removed": max(0, faces_before - len(bm.faces)),
        "triangles_joined": max(0, tris_before - tris_after),
    }, {"max_face_angle_deg": float(face_deg), "max_shape_angle_deg": float(shape_deg)}


def _step_voxel_remesh(bm, spec, path, ctx):
    from ..optimize import remesh_voxel

    _step_keys(spec, ("voxel_size", "adaptivity", "smooth_normals"), path)
    positions, *_ = _arrays(bm)
    diag = _diagonal(positions)
    default_size = 0.05 if diag <= 0.0 else max(diag / 64.0, 1e-4)
    voxel_size = _positive(spec.get("voxel_size"), f"{path}.voxel_size", default_size, allow_zero=False)
    adaptivity = spec.get("adaptivity", 0.0)
    adaptivity = _positive(adaptivity, f"{path}.adaptivity", 0.0, allow_zero=True)
    if adaptivity > 1.0:
        raise RepairError("INVALID_PARAM", "adaptivity must be from 0 to 1.", f"{path}.adaptivity", {})
    smooth = spec.get("smooth_normals", True)
    if not isinstance(smooth, bool):
        raise RepairError("INVALID_PARAM", "smooth_normals must be a boolean.", f"{path}.smooth_normals", {})
    before = _counts(bm)

    def run(obj):
        remesh_voxel(
            obj,
            voxel_size=float(voxel_size),
            adaptivity=float(adaptivity),
            smooth_normals=smooth,
            project_uvs=False,
        )

    try:
        _bmesh_via_temp(bm, "_blinder_repair_voxel", run)
    except (ValueError, RuntimeError, TypeError) as exc:
        raise RepairError("MESH_OP_FAILED", f"voxel_remesh stopped: {exc}. Nothing was written.", path, {}) from exc
    after = _counts(bm)
    return {
        "verts_removed": max(0, before["verts"] - after["verts"]),
        "faces_removed": max(0, before["faces"] - after["faces"]),
        "faces_added": max(0, after["faces"] - before["faces"]),
    }, {"voxel_size": float(voxel_size), "adaptivity": float(adaptivity)}


def _step_quad_remesh(bm, spec, path, ctx):
    from ..remesh import remesh_quadriflow

    _step_keys(spec, ("target_faces", "preserve_sharp", "preserve_boundary"), path)
    target = spec.get("target_faces", 400)
    if isinstance(target, bool) or not isinstance(target, int) or target < 4:
        raise RepairError("INVALID_PARAM", "target_faces must be an integer >= 4.", f"{path}.target_faces", {})
    preserve_sharp = spec.get("preserve_sharp", False)
    preserve_boundary = spec.get("preserve_boundary", False)
    if not isinstance(preserve_sharp, bool) or not isinstance(preserve_boundary, bool):
        raise RepairError("INVALID_PARAM", "preserve_sharp and preserve_boundary must be booleans.", path, {})
    before = _counts(bm)
    seed = int(ctx.get("seed", 0))

    def run(obj):
        remesh_quadriflow(
            obj,
            target_faces=int(target),
            preserve_sharp=preserve_sharp,
            preserve_boundary=preserve_boundary,
            seed=seed,
        )

    try:
        _bmesh_via_temp(bm, "_blinder_repair_quad", run)
    except (ValueError, RuntimeError, TypeError) as exc:
        raise RepairError("MESH_OP_FAILED", f"quad_remesh stopped: {exc}. Nothing was written.", path, {}) from exc
    after = _counts(bm)
    quads = sum(1 for face in bm.faces if len(face.verts) == 4)
    return {
        "verts_removed": max(0, before["verts"] - after["verts"]),
        "faces_removed": max(0, before["faces"] - after["faces"]),
        "faces_added": max(0, after["faces"] - before["faces"]),
    }, {"target_faces": int(target), "quads": int(quads), "seed": seed}


def _diagnose_mesh(bm) -> dict:
    from ..sculpt.mesh import fan_triangles, signed_volume

    counts = _counts(bm)
    positions, starts, totals, loops = _arrays(bm)
    triangles = fan_triangles(starts, totals, loops) if len(totals) else np.zeros((0, 3), dtype=np.int32)
    volume = float(signed_volume(positions, triangles)) if len(triangles) else 0.0
    diag = _diagonal(positions)
    area_rel = 1e-12
    degenerate = 0
    bm.normal_update()
    for face in bm.faces:
        if face.calc_area() <= area_rel * diag * diag:
            degenerate += 1
    loose = 0
    if len(bm.faces):
        report = parts_report(
            positions,
            starts,
            totals,
            loops,
            total_faces=len(bm.faces),
            bbox_diagonal=diag,
        )
        loose = int(sum(1 for item in report["items"] if item["is_floater"]))
        parts = int(report["count"])
    else:
        parts = 0
    inverted = volume < 0.0
    return {
        "non_manifold_edges": counts["non_manifold_edges"],
        "boundary_edges": counts["boundary_edges"],
        "holes": counts["boundary_edges"] > 0,
        "loose_parts": loose,
        "parts": parts,
        "inverted_normals": inverted,
        "degenerate_faces": degenerate,
        "signed_volume_m3": volume,
    }


def _auto_steps(bm) -> list[dict]:
    diagnosis = _diagnose_mesh(bm)
    steps: list[dict] = [{"op": "weld"}, {"op": "remove_degenerate"}]
    if diagnosis["loose_parts"] > 0:
        steps.append({"op": "remove_floaters", "mode": "small"})
    if diagnosis["non_manifold_edges"] > 0:
        steps.append({"op": "fix_non_manifold", "strategy": "auto"})
        steps.append({"op": "remove_internal"})
    if diagnosis["holes"]:
        steps.append({"op": "fill_holes", "method": "harmonic"})
        steps.append({"op": "close_shell"})
    if diagnosis["inverted_normals"] or diagnosis["non_manifold_edges"] > 0 or diagnosis["holes"]:
        steps.append({"op": "fix_normals", "method": "orient_outward"})
    else:
        steps.append({"op": "fix_normals", "method": "orient_consistent"})
    return steps


_STEPS = {
    "weld": (_step_weld, ("merge_dist",)),
    "remove_degenerate": (_step_degenerate, ("min_area_rel", "min_edge")),
    "remove_floaters": (_step_floaters, ("mode", "max_faces_frac", "max_volume_frac", "max_gap_rel")),
    "fix_non_manifold": (_step_non_manifold, ("strategy", "max_iterations")),
    "fill_holes": (_step_fill_holes, None),
    "fix_normals": (_step_normals, ("method",)),
    "fix_self_intersections": (_step_self_intersections, None),
    "denoise": (_step_denoise, None),
    "decimate": (_step_decimate, None),
    "remove_internal": (_step_remove_internal, None),
    "close_shell": (_step_close_shell, None),
    "recenter": (_step_recenter, None),
    "triangulate": (_step_triangulate, None),
    "quadify": (_step_quadify, None),
    "voxel_remesh": (_step_voxel_remesh, None),
    "quad_remesh": (_step_quad_remesh, None),
}


def resolve_pipeline(preset, pipeline, bm=None):
    """Return ``(steps, source, warnings)``."""
    warnings: list[dict] = []
    available = sorted(set(_PRESETS) | {_AUTO_PRESET})
    if pipeline is not None:
        if not isinstance(pipeline, list) or not pipeline:
            raise RepairError("INVALID_PARAM", "pipeline must be a non-empty list.", "pipeline", {})
        steps = []
        for index, spec in enumerate(pipeline):
            path = f"pipeline[{index}]"
            name = spec.get("op") if isinstance(spec, dict) else None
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
            {"presets": available, "ops": list(_IMPLEMENTED)},
        )
    if preset == _AUTO_PRESET:
        if bm is None:
            raise RepairError("INTERNAL", "auto preset needs a mesh to diagnose.", "preset", {})
        steps = _auto_steps(bm)
        warnings.append({
            "code": "AUTO_DIAGNOSIS",
            "message": "Preset auto diagnosed the mesh and resolved a cleanup pipeline.",
            "path": "preset",
            "details": _diagnose_mesh(bm),
        })
        return steps, "preset", warnings
    if preset in _PRESETS:
        later = _PRESET_LATER.get(preset, [])
        if later:
            warnings.append({
                "code": "STEP_LATER",
                "message": f"Preset {preset} also runs {later} in the spec. Those steps are later and were skipped.",
                "path": "preset",
            })
        return [dict(step) for step in _PRESETS[preset]], "preset", warnings
    raise RepairError(
        "INVALID_PARAM", f"Unknown preset {preset!r}.", "preset", {"available": available}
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


def _parse_guards(guards) -> dict:
    parsed = {
        "max_displacement_m": None,
        "max_hausdorff_m": None,
        "max_hausdorff_rel": None,
        "max_volume_change_pct": None,
        "silhouette_min": None,
    }
    if guards is None:
        return parsed
    if not isinstance(guards, dict):
        raise RepairError("INVALID_PARAM", "guards must be an object.", "guards", {})
    bad = sorted(set(guards) - set(_GUARD_KEYS))
    if bad:
        raise RepairError(
            "INVALID_PARAM",
            f"Unknown guard {bad[0]!r}. Valid: {list(_GUARD_KEYS)}.",
            f"guards.{bad[0]}",
            {"valid_keys": list(_GUARD_KEYS)},
        )
    parsed["max_displacement_m"] = _positive(
        guards.get("max_displacement_m"), "guards.max_displacement_m", None, allow_zero=False
    )
    parsed["max_hausdorff_m"] = _positive(
        guards.get("max_hausdorff_m"), "guards.max_hausdorff_m", None, allow_zero=False
    )
    parsed["max_hausdorff_rel"] = _positive(
        guards.get("max_hausdorff_rel"), "guards.max_hausdorff_rel", None, allow_zero=False
    )
    parsed["max_volume_change_pct"] = _positive(
        guards.get("max_volume_change_pct"), "guards.max_volume_change_pct", None, allow_zero=False
    )
    if "require_silhouette_iou" in guards:
        parsed["silhouette_min"] = _parse_silhouette_guard(
            guards.get("require_silhouette_iou"), "guards.require_silhouette_iou"
        )
    return parsed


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
        guard_values = _parse_guards(guards)
        obj = _lookup(object, "object")
        diagnose_bm = None
        try:
            if preset == _AUTO_PRESET and pipeline is None:
                import bmesh

                diagnose_bm = bmesh.new()
                diagnose_bm.from_mesh(obj.data)
            steps, source, warnings = resolve_pipeline(preset, pipeline, diagnose_bm)
        finally:
            if diagnose_bm is not None:
                diagnose_bm.free()
        return _execute(
            worker, obj, steps, source, warnings, guard_values, dry_run, want_checkpoint, checkpoint, rid, seed, started
        )
    except RepairError as exc:
        return exc.as_dict(rid)


def _execute(worker, obj, steps, source, warnings, guard_values, dry_run, want_checkpoint, checkpoint, rid, seed, started):
    import bmesh

    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        if not _finite(bm):
            raise RepairError("INVALID_MESH", "The mesh has non-finite coordinates.", "object", {})
        base_positions, *_ = _arrays(bm)
        before = _counts(bm)
        ctx = {
            "tripped": [],
            "max_displacement_m": guard_values["max_displacement_m"],
            "guards": guard_values,
            "object": obj,
            "matrix_world": np.array(obj.matrix_world, dtype=np.float64).copy(),
            "warnings": warnings,
            "seed": seed,
        }
        reports = []
        for index, spec in enumerate(steps):
            path = f"pipeline[{index}]" if source == "given" else f"preset.steps[{index}]"
            ctx["step_index"] = index
            step_before = _counts(bm)
            step_started = time.perf_counter()
            func = _STEPS[spec["op"]][0]
            try:
                counts, extra = func(bm, spec, path, ctx)
            except RepairError:
                raise
            except (ValueError, RuntimeError) as exc:
                raise RepairError(
                    "MESH_OP_FAILED",
                    f"{spec['op']} stopped: {exc}. Nothing was written.",
                    path,
                    {"op": spec["op"], "exception": type(exc).__name__},
                ) from exc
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
                    if k.endswith(("removed", "added", "filled", "fixed", "flipped", "moved"))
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
