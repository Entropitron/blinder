"""LCQRemesh: a triangle mesh and a guiding cross field in, a quad mesh with closed edge loops out.

The stages, as in the paper:

1. **Field processing** (`candidates.repair`, `lcqremesh.field`). Where the field is least confident
   (`curvature_share` of the faces) it takes the surface's principal curvature directions; it is aligned with every
   boundary, with a collar of concentric rings round each opening and round the tips of protrusions; close +1/-1
   singularity pairs are cancelled; and singularities within `rim_clearance` edge lengths of a boundary are moved
   off it. Which loops survive depends on the collar size in a way the field alone does not predict, so the rest
   of the pipeline runs for each of `collar_sizes` in parallel, and the mesh with the most varied closed edge loops
   (`variety`) is kept among those that keep the surface (`candidates.best`).
2. **Loop extraction** (`lcqremesh.loops.rings`). Closed field lines are traced from seeds on the surface,
   grouped into families by the singularities and boundaries on each side, and filtered by their sideways shift.
3. **Loop-constrained parameterization** (`lcqremesh.param.remesh`). AutoRemesher's MIQ-style parameterization
   (`cpp/ring_parameterizer`) holds the sideways shift of one representative loop per family at zero, and
   libQEx (`cpp/qex_extract`) extracts the quads. Every boundary is a grid line, so every opening's rim is an
   edge loop. Parts the quads lose or flatten get a denser grid (`candidates.cover`), and the quads are relaxed and
   untangled on the surface (`param.remesh.relax`, `param.remesh.untangle`).

With `symmetry` on, a mirror-symmetric input comes out its own mirror image (`lcqremesh.symmetry`): each half is
meshed welded to its mirror image, the field mirrored and the map solved whole with every corner tied to its image.

`remesh_mesh` writes, under its output folder: `quads.obj`, `report.json` (counts, quality, the candidates'
scores) and `field.npz` (the processed per-face directions the quads were built on).
"""
from __future__ import annotations

import json
import time

from pathlib import Path

import numpy as np
from trimesh import Trimesh

from lcqremesh.field.io import orient_field, read_field
from lcqremesh.mesh import metrics as meshreport
from lcqremesh.mesh import topology as quadtopo
from lcqremesh import candidates as starts, symmetry
from lcqremesh import sharp_edges as _sharp
from lcqremesh.field import curvature
from lcqremesh.field import repair as field_repair
from lcqremesh.mesh import cleanup
from lcqremesh.param import remesh


def load(mesh_path, field_path, clean, log=print, carry=()):
    """Read the input triangles and the per-face cross field at `field_path`, and clean the triangles.

    Repeated faces, flaps (`remesh.drop_flaps`), the extra faces on edges shared by three or more faces
    (`remesh.drop_crowding_faces`) and unused vertices are dropped (an unused vertex would read as a
    singularity of index 4: its angle defect is a whole turn); faces wound against their neighbours are
    turned (`remesh.orient_consistently`) and non-manifold vertices split. The field is brought into the
    mesh's frame (`orient_field`). With `clean`, needles are collapsed and caps flipped (`cleanup.improve`).

    Returns (vertices, triangles, directions, frame), directions and frame None without a field; with
    `carry` (names of other per-face arrays in an `.npz` field) a dict of those follows, face for face
    with the returned triangles (empty for other field formats)."""
    vertices, triangles = quadtopo.read_triangles(str(mesh_path))
    given = len(triangles)
    triangles, kept = remesh.drop_repeated_faces(triangles)
    triangles, unflapped = remesh.drop_flaps(triangles)
    kept = kept[unflapped]
    if len(kept) < given:
        log(f"dropped {given - len(kept)} repeated or stray faces")
    crowded = remesh.crowded_edges(triangles)
    if crowded:
        count = len(triangles)
        triangles, uncrowded = remesh.drop_crowding_faces(vertices, triangles)
        kept = kept[uncrowded]
        log(f"{crowded} edges were shared by three or more faces: dropped {count - len(triangles)} faces")
    triangles, turned = remesh.orient_consistently(triangles)
    if turned:
        log(f"turned {turned} faces to agree with the faces around them")
    used = np.unique(triangles)
    if len(used) < len(vertices):
        log(f"dropped {len(vertices) - len(used)} vertices no face uses")
        renumber = np.full(len(vertices), -1, dtype=np.int64)
        renumber[used] = np.arange(len(used))
        vertices, triangles = vertices[used], renumber[triangles]
    triangles, origin = remesh.split_bowties(triangles)
    if len(origin) > len(vertices):
        log(f"split {len(origin) - len(vertices)} non-manifold vertices")
        vertices = vertices[origin]
    directions, frame, extra = None, None, {}
    if field_path is not None:
        directions, frame = orient_field(read_field(str(field_path), given)[kept], vertices, triangles)
        if carry and str(field_path).endswith(".npz"):   # a .rosy holds the directions alone
            stored = np.load(field_path)
            extra = {name: np.asarray(stored[name])[kept] for name in carry if name in stored.files}
    if clean:
        count = len(triangles)
        vertices, triangles, source = cleanup.improve(vertices, triangles)
        if directions is not None:
            directions = directions[source]
        extra = {name: values[source] for name, values in extra.items()}
        log(f"slivers cleaned: {count} -> {len(triangles)} triangles")
    return (vertices, triangles, directions, frame) + ((extra,) if carry else ())


def face_areas(vertices, triangles):
    return 0.5 * np.linalg.norm(np.cross(vertices[triangles[:, 1]] - vertices[triangles[:, 0]],
                                         vertices[triangles[:, 2]] - vertices[triangles[:, 0]]), axis=1)


def repair_inputs(reference, h, p, options, log=print, local=None, found=None):
    """What the field processing works from (`candidates.repair`'s `shared`): the local edge length, the
    holes, how far out a small hole's collar may reach, thin plates' edges and, when some candidate
    needs them, the protrusions. `p` are the parameters, `options` the candidates' (one per collar size).
    `local` and `found` (protrusions), when given, are taken as they are."""
    vertices = reference.vertices
    found = found or {}
    if local is None:
        local = field_repair.local_edge_length(reference, h, remesh.grid_density(reference, h))
    holes = field_repair.holes(reference)
    small = lambda hole: (np.linalg.norm(vertices[hole] - vertices[np.roll(hole, -1)], axis=1).sum()  # noqa: E731
                          < p["hole_collar_min_perimeter"] * h)
    shared = {"holes": holes, "local": local, "plates": field_repair.plate_edges(reference, h),
              "reach": [field_repair.collar_reach(reference, hole, local, max(o["hole_collar_levels"] for o in options))
                        if small(hole) else None for hole in holes]}
    if len(shared["plates"]):
        log(f"{len(shared['plates'])} plate edges")
    if any(reach is not None for reach in shared["reach"]):
        log(f"small holes collared {[reach for reach in shared['reach'] if reach is not None]} levels out")
    if any(o["align_boundary"] and o["protrusion_collars"] for o in options):
        shared["protrusions"] = found["protrusions"] if "protrusions" in found else field_repair.protrusions(
            reference, h)
        log(f"{len(shared['protrusions'])} protrusions, rings between levels "
            f"{[(first, last) for _, first, last in shared['protrusions']]}")
    return shared


def mirror_plane(vertices, triangles, h, options, log=print):
    """The plane to mesh the input symmetric in, when `options` (the parameters' `symmetry`) ask for it and the input
    is mirror-symmetric (`symmetry.plane`), else None; and the report's entry on it."""
    if not options["enabled"]:
        return None, {"enabled": False}
    found, measured = symmetry.plane(vertices, triangles, h, options["tolerance"], options["share"],
                                     options["limit"])
    off = (f"{100 * measured['over_tolerance']:.2f}% of the surface over {options['tolerance']:g} h from its mirror "
           f"image, at most {measured['max']:.2f} h")
    if measured["symmetric"]:
        log(f"mirror-symmetric in {found.describe()} ({off}): meshed its own mirror image")
    else:
        log(f"not mirror-symmetric: most nearly in {found.describe()}, with {off} (at most "
            f"{100 * options['share']:g}% over {options['tolerance']:g} h and {options['limit']:g} h allowed); "
            "meshed as it is")
    return (found if measured["symmetric"] else None), {
        "enabled": True, "plane": found.describe(), "normal": found.normal.tolist(), "offset": found.offset,
        **measured}


def mirrored(reference, shared, plane, h, p, options, log=print, blended=None):
    """What a mirror-symmetric input is meshed on (`candidates.Base`, one per side of `plane`): the input's
    half there welded to its mirror image (`symmetry.whole`), with the half's field mirrored and what the
    field processing works from (`repair_inputs`) -- the holes and plates found again there, the rest
    carried over from `shared`, the whole input's: the local edge length, and the protrusions on either
    side of the input, each with its mirror image. `p` are the parameters, `options` the candidates'.
    `blended` (a field on the input, like `reference`) becomes each side's `blended` alike."""
    bases = []
    for side in (1, -1):
        part = symmetry.half(reference.vertices, reference.faces, plane, side)
        whole = symmetry.whole(part)
        field = quadtopo.TriangleField(whole.vertices, whole.faces,
                                       whole.symmetric(np.concatenate([reference.u[part.parent]] * 2)))
        both = lambda vertices: whole.both(part.mirrored_vertices(vertices))  # noqa: E731
        found = {}
        if "protrusions" in shared:
            found["protrusions"] = sorted({(int(tip), first, last) for v, first, last in shared["protrusions"]
                                           for tip in both([v])})
        carried = repair_inputs(field, h, p, options, log=lambda message: None,
                                local=part.values(shared["local"])[whole.source], found=found)
        other = None if blended is None else quadtopo.TriangleField(
            whole.vertices, whole.faces, whole.symmetric(np.concatenate([blended.u[part.parent]] * 2)))
        bases.append(starts.Base(field, carried, whole=whole, blended=other))
    log(f"halves: {[len(base.whole.half.triangles) for base in bases]} triangles, each meshed with its mirror image")
    return bases


def finish(field, base, reference, h, floor, ring_options, p, shared, log=print):
    """The final quads of `field`, on `base` (`candidates.Base`): the candidate's own coverage remesh when
    nothing changed since, else a new one; evened out (`remesh.relax`, under `p["relax"]` when given) and
    folded quads untangled -- on a mirror-symmetric input, the two sides alike, and left each other's exact
    mirror image. Returns (remesh, quad vertices, edge loops, report entries).

    The report measures the quads against `reference`, the whole input's field as given."""
    vertices, triangles = reference.vertices, reference.faces
    covered = getattr(field, "_coverage_result", None)
    if (covered is not None and covered[0] == float(h) and covered[1] == ring_options
            and np.array_equal(covered[2], field.theta)
            and ((covered[3] is None and floor is None)
                 or (covered[3] is not None and floor is not None and np.array_equal(covered[3], floor)))):
        result = covered[4]
        log("reusing the unchanged final coverage remesh")
    else:
        result = remesh.remesh(field, h, ring_options=ring_options, floor=floor, mirror=base.mirror, log=log)
    if not result.stats["valid"]:
        raise RuntimeError(f"the final integer-grid map is not valid: {result.stats}")
    if len(result.quads):
        used = np.unique(result.quads)
        unused_vertices = int(len(result.vertices) - len(used))
        if unused_vertices > 0:
            remap = np.full(len(result.vertices), -1, dtype=np.int64)
            remap[used] = np.arange(len(used), dtype=np.int64)
            result.vertices = result.vertices[used]
            result.quads = remap[result.quads]
            if getattr(result, "twin", None) is not None:
                old_twin = np.asarray(result.twin, dtype=np.int64)
                twin_used = old_twin[used]
                result.twin = np.where(twin_used >= 0, remap[np.maximum(twin_used, 0)], -1)
    else:
        unused_vertices = int(len(result.vertices))
    loops = remesh.edge_loops(result.vertices, result.quads)
    from lcqremesh.mesh.proximity import surface_query
    query = surface_query(Trimesh(vertices, triangles, process=False))
    nearest = lambda points: query.on_surface(points)[2]  # noqa: E731
    project = lambda points: query.on_surface(points)[0]  # noqa: E731
    settle = None
    if base.whole is not None:
        part = base.whole.half
        project = part.through(project)
        settle = lambda moved: symmetry.symmetrize(moved, result.twin, part.plane, part.side)  # noqa: E731
    quad_vertices = result.vertices
    if p.get("relax"):
        quad_vertices = remesh.relax(quad_vertices, result.quads, project, settle=settle, **p["relax"])
    quad_vertices, untangled = remesh.untangle(quad_vertices, result.quads, project, reach=0.5 * h, settle=settle)
    face_area = face_areas(base.reference.vertices, base.reference.faces)        # the floor's faces
    report = {
        "edge_length": h, "quads": int(len(result.quads)), "vertices": int(len(quad_vertices)), "unused_vertices": unused_vertices,
        "closed_edge_loops": loops["closed_loops"], "loop_edge_fraction": loops["loop_edge_fraction"],
        "loop_families": loops["families"], "variety": remesh.variety(loops["families"], **p["variety"]),
        "irregular_vertices": loops["irregular_vertices"], "valences": loops["valences"],
        "quality": remesh.quality(quad_vertices, result.quads, reference, nearest),
        "uncovered_area": remesh.uncovered_area(vertices, triangles, quad_vertices, result.quads, h),
        "rings_round_holes": remesh.rings_round(vertices, triangles, shared["holes"], quad_vertices, result.quads, h),
        "refined_area": 0.0 if floor is None else float(face_area[floor > 0].sum() / face_area.sum()),
        "untangled_vertices": untangled,
        "field_change_mean_degrees": float(meshreport.cross_angle(field.u, base.reference.u,
                                                                  base.reference.normals).mean()),
        "singularities": {"input": len(reference.singular_vertices()), "used": len(field.singular_vertices())},
        "rings": [{"singularities_inside": len(r.key[0]), "boundaries_inside": list(r.key[1]),
                   "length": float(r.length), "holonomy": float(r.holonomy), "traces": int(r.count),
                   "accepted": bool(r.accepted)} for r in result.rings],
        "map": result.stats,
    }
    return result, quad_vertices, loops, report


def write(out, result, quad_vertices, loops, field, floor, report, log=print):
    """`quads.obj`, `field.npz` (the directions the quads were built on, their singularities, the
    triangles -- on a mirror-symmetric input, a half's and their mirror image -- and the density floor)
    and `report.json` under `out`."""
    out.mkdir(parents=True, exist_ok=True)
    quadtopo.write_obj(out / "quads.obj", quad_vertices, result.quads,
                       f"LCQRemesh: {len(result.quads)} quads, {loops['closed_loops']} closed edge loops")
    np.savez_compressed(out / "field.npz", direction_u=field.u, singular_vertices=np.array(
        sorted(field.singular_vertices())), vertices=field.vertices, faces=field.faces,
        floor=np.zeros(0) if floor is None else floor)
    report["sharp_lock"] = {
        "hard_edge_degrees": remesh.HARD_EDGE_DEGREES if remesh.HARD_EDGE_SETTINGS["degrees"] is None else float(remesh.HARD_EDGE_SETTINGS["degrees"]),
        "min_crease": remesh.MIN_CREASE if remesh.HARD_EDGE_SETTINGS["min_crease"] is None else float(remesh.HARD_EDGE_SETTINGS["min_crease"]),
        "sharp_edges_file": _sharp.STATE.get("source"),
        "parameterizations": len(_sharp.STATE.get("calls", [])),
        "sharp_edges_locked": int(sum(c["sharp_edges_locked"] for c in _sharp.STATE.get("calls", []))),
        "sharp_chains_locked": int(sum(c["sharp_chains_locked"] for c in _sharp.STATE.get("calls", []))),
        "marked_edges_mapped": int(sum(c["marked_edges_mapped"] for c in _sharp.STATE.get("calls", []))),
        "per_parameterization": list(_sharp.STATE.get("calls", [])),
    }
    (out / "report.json").write_text(json.dumps(report, indent=1, default=float) + "\n")
    log(f"{len(result.quads)} quads, {loops['closed_loops']} closed edge loops "
        f"({100 * loops['loop_edge_fraction']:.1f}% of edges) in families {loops['families']} "
        f"(variety {report['variety']:.1f}), {loops['irregular_vertices']} singularities, "
        f"{report['quality']['inverted_quads']} inverted, {100 * report['uncovered_area']:.1f}% of the input "
        f"uncovered, rings round the holes {report['rings_round_holes']}, "
        + f"edge-field angle "
        f"{report['quality']['edge_field_angle_degrees_mean']:.2f} deg")


def _face_components(vertices, triangles, directions):
    """Return (n_components, face_labels) over face adjacency (shared interior edges)."""
    import scipy.sparse as sp
    tf = quadtopo.TriangleField(vertices, triangles, directions)
    adj = tf.adjacent
    f = np.repeat(np.arange(len(triangles)), 3)
    g = adj.reshape(-1)
    m = g >= 0
    graph = sp.coo_matrix((np.ones(int(m.sum()), dtype=np.int8), (f[m], g[m])),
                          shape=(len(triangles), len(triangles)))
    return sp.csgraph.connected_components(graph, directed=False)


def _remesh_component(vertices, triangles, directions, stored, p, log, started):
    """Run the full single-component LCQRemesh pipeline on one face-connected component."""
    reference = quadtopo.TriangleField(vertices, triangles, directions)
    if "density_scale" in stored and len(stored["density_scale"]) == len(triangles):
        reference._density_scale = np.asarray(stored["density_scale"], dtype=np.float64)
    if all(k in stored for k in ("sym_src_centroid", "sym_twin_centroid", "sym_weight")):
        # v6.1: rebuild L/R face pairs on this (cleaned) mesh from exported centroids, so the
        # correspondence survives face dropping/reindexing in load().
        from scipy.spatial import cKDTree
        src_c = np.asarray(stored["sym_src_centroid"], dtype=np.float64)
        twin_c = np.asarray(stored["sym_twin_centroid"], dtype=np.float64)
        w_s = np.asarray(stored["sym_weight"], dtype=np.float64)
        fc = vertices[triangles].mean(axis=1)
        tree = cKDTree(src_c)
        d_src, i_src = tree.query(fc, k=1)
        _, j_twin = cKDTree(fc).query(twin_c[i_src], k=1)
        diag = float(np.linalg.norm(vertices.max(axis=0) - vertices.min(axis=0)))
        w_f = np.where(d_src < 0.01 * diag, w_s[i_src], 0.0)
        w_f[j_twin == np.arange(len(fc))] = 0.0
        reference._sym_pairs = (j_twin.astype(np.int64), w_f)
        log(f"v6.1 partial-symmetry pairs: {100 * (w_f > 0.1).mean():.1f}% of faces matched (w>0.1), "
            f"mean w {w_f.mean():.3f}, centroid match max {d_src.max() / diag * 100:.3f}% diag")
    h = float(np.sqrt(face_areas(vertices, triangles).sum() / max(int(p["target_quads"]), 1)))
    log(f"{len(reference.singular_vertices())} singularities in the field; edge length {h:.4f} "
        f"for ~{p['target_quads']} quads")
    plane, symmetric = mirror_plane(vertices, triangles, h, p["symmetry"], log=log)

    ring_options = dict(p["rings"])
    options = [{**p, "hole_collar_levels": size} for size in p["collar_sizes"]]
    shared = repair_inputs(reference, h, p, options, log=log)
    blended = None
    if p["curvature_share"] > 0 and "confidence" in stored:
        blended, taken = curvature.blend(reference, stored["confidence"], p["curvature_share"])
        if getattr(reference, "_density_scale", None) is not None:
            blended._density_scale = reference._density_scale
        if getattr(reference, "_sym_pairs", None) is not None:
            blended._sym_pairs = reference._sym_pairs
        log(f"blended field: {100 * taken.mean():.0f}% of the faces along the curvature, where the field is least sure")
    bases = ([starts.Base(reference, shared, blended=blended)] if plane is None
             else mirrored(reference, shared, plane, h, p, options, log=log, blended=blended))
    if getattr(reference, "_conformal_components", None):
        cc = reference._conformal_components
        log(f"conformal_scale: {cc['count']} components (empty_row_pins={cc['empty_row_pins']}, top areas={cc['areas'][:6]})")
    chosen, field, floor, start_table = starts.best(
        reference, bases, h, options, shared, ring_options=ring_options, coverage=p["coverage"],
        objective=p["variety"], workers=p["workers"],
        finish_by=time.time() + 0.9 * (started + p["time_limit"] - time.time()),
        target_quads=p["target_quads"], log=log)
    if chosen is None or field is None:
        return None, None, None, None, None, {
            "failed": True, "error": "all candidates failed",
            "quads": 0, "closed_edge_loops": 0, "irregular_vertices": 0,
            "symmetry": symmetric, "starts": start_table,
        }
    base = bases[chosen % len(bases)]
    size = p["collar_sizes"][chosen // len(bases)]
    log(f"start {starts.name(bases, chosen)} (collars {size} levels): {len(field.singular_vertices())} singularities")
    result, quad_vertices, loops, measured = finish(field, base, reference, h, floor, ring_options, p, shared, log=log)
    extra = {
        **measured,
        "symmetry": symmetric if base.whole is None else {**symmetric, "side": base.whole.half.side},
        "start": chosen, "collar_size": size, "starts": start_table,
    }
    return result, quad_vertices, loops, field, floor, extra


def remesh_mesh(mesh_path, field_path, out, parameters, log=None):
    """Remesh the triangle mesh at mesh_path along the cross field at field_path into out: quads.obj,
    report.json and field.npz. Supports both single-component and multi-component meshes."""
    p = parameters
    started = time.time()
    if log is None:
        log = lambda message: print(f"[{time.time() - started:6.1f}s] {message}", flush=True)  # noqa: E731
    vertices, triangles, directions, frame, stored = load(mesh_path, field_path, p["clean_triangles"], log=log,
                                                          carry=("confidence", "density_scale", "sym_src_centroid", "sym_twin_centroid", "sym_weight"))
    from lcqremesh import sharp_edges as _sharp
    remesh.HARD_EDGE_SETTINGS["degrees"] = float(p.get("hard_edge_degrees", remesh.HARD_EDGE_DEGREES))
    remesh.HARD_EDGE_SETTINGS["min_crease"] = float(p.get("min_crease", remesh.MIN_CREASE))
    _sharp.configure(p, mesh_path)
    if _sharp.STATE["segments"] is not None:
        log(f"sharp edges: {len(_sharp.STATE['segments'])} artist-marked edges from {_sharp.STATE['source']}")
    n_comp, face_labels = _face_components(vertices, triangles, directions)
    out = Path(out)
    _sharp.STATE["calls"] = []

    if n_comp == 1:
        result, quad_vertices, loops, field, floor, info = _remesh_component(
            vertices, triangles, directions, stored, p, log, started)
        report = {
            "mesh": str(mesh_path), "field": str(field_path), "field_frame": frame,
            **info, "seconds": round(time.time() - started, 1),
        }
        if info.get("failed"):
            out.mkdir(parents=True, exist_ok=True)
            report["sharp_lock"] = {
                "hard_edge_degrees": float(p.get("hard_edge_degrees", 90.0)),
                "min_crease": float(p.get("min_crease", 2.0)),
                "sharp_edges_file": p.get("sharp_edges"),
                "parameterizations": len(_sharp.STATE.get("calls", [])),
                "sharp_edges_locked": int(sum(c["sharp_edges_locked"] for c in _sharp.STATE.get("calls", []))),
                "sharp_chains_locked": int(sum(c["sharp_chains_locked"] for c in _sharp.STATE.get("calls", []))),
                "marked_edges_mapped": int(sum(c["marked_edges_mapped"] for c in _sharp.STATE.get("calls", []))),
                "per_parameterization": list(_sharp.STATE.get("calls", [])),
            }
            (out / "report.json").write_text(json.dumps(report, indent=1, default=float) + "\n")
            log(f"failed: all candidates failed; wrote {out / 'report.json'}")
            return report
        write(out, result, quad_vertices, loops, field, floor, report, log=log)
        return report

    # Multi-component mesh: remesh each face-connected component with area-proportional quad budget
    areas = face_areas(vertices, triangles)
    total_area = float(areas.sum())
    comp_order = sorted(range(n_comp), key=lambda c: -float(areas[face_labels == c].sum()))
    log(f"multi-component mesh: {n_comp} face-connected components (total area {total_area:.4f}); remeshing per component")

    all_qv = []
    all_q = []
    v_offset = 0
    comp_reports = []
    comp_failures = []
    total_unused = 0
    total_untangled = 0
    sing_in_sum = 0
    sing_used_sum = 0
    fc_area_weighted = 0.0
    fc_area_total = 0.0
    refined_area_sum = 0.0

    for idx_c, cid in enumerate(comp_order):
        fmask = face_labels == cid
        c_faces_orig = triangles[fmask]
        c_area = float(areas[fmask].sum())
        if len(c_faces_orig) < 4 or c_area <= 0.0:
            comp_failures.append({"component": int(cid), "faces": int(len(c_faces_orig)), "reason": "too_small"})
            continue
        used_v = np.unique(c_faces_orig)
        remap_v = np.full(len(vertices), -1, dtype=np.int64)
        remap_v[used_v] = np.arange(len(used_v), dtype=np.int64)
        c_V = vertices[used_v]
        c_T = remap_v[c_faces_orig]
        c_U = directions[fmask]
        c_stored = {k: v[fmask] for k, v in stored.items() if hasattr(v, "__len__") and len(v) == len(triangles)}
        c_target = max(12, int(round(p["target_quads"] * (c_area / total_area))))
        c_p = {**p, "target_quads": c_target}
        # Small islands only need 1 collar size to keep runtime crisp
        if c_area / total_area < 0.02 and len(c_p["collar_sizes"]) > 1:
            c_p["collar_sizes"] = [c_p["collar_sizes"][0]]
        c_log = (lambda m: None) if idx_c >= 6 else (lambda m, _c=cid: log(f"[comp {_c}] {m}"))
        try:
            c_res, c_qv, c_loops, c_field, c_floor, c_info = _remesh_component(
                c_V, c_T, c_U, c_stored, c_p, c_log, started)
        except Exception as err:
            comp_failures.append({"component": int(cid), "faces": int(len(c_T)), "area": round(c_area, 6), "error": repr(err)})
            continue
        if c_info.get("failed") or c_res is None or len(c_res.quads) == 0:
            comp_failures.append({"component": int(cid), "faces": int(len(c_T)), "area": round(c_area, 6), "starts": c_info.get("starts")})
            continue
        all_qv.append(c_qv)
        all_q.append(c_res.quads + v_offset)
        v_offset += len(c_qv)
        total_unused += int(c_info.get("unused_vertices", 0))
        total_untangled += int(c_info.get("untangled_vertices", 0))
        sing_in_sum += int(c_info["singularities"]["input"])
        sing_used_sum += int(c_info["singularities"]["used"])
        fc_area_weighted += float(c_info["field_change_mean_degrees"]) * c_area
        fc_area_total += c_area
        refined_area_sum += float(c_info.get("refined_area", 0.0)) * c_area
        comp_reports.append({
            "component": int(cid), "faces": int(len(c_T)), "area_share": round(c_area / total_area, 4),
            "target_quads": c_target, "quads": int(len(c_res.quads)),
            "loops": int(c_info["closed_edge_loops"]), "variety": round(float(c_info["variety"]), 2),
            "inverted": int(c_info["quality"]["inverted_quads"]),
        })

    if not all_q:
        report = {
            "mesh": str(mesh_path), "field": str(field_path), "field_frame": frame,
            "failed": True, "error": "all components failed",
            "components": int(n_comp), "component_failures": comp_failures,
            "quads": 0, "closed_edge_loops": 0, "irregular_vertices": 0,
            "seconds": round(time.time() - started, 1),
        }
        out.mkdir(parents=True, exist_ok=True)
        report["sharp_lock"] = {
            "hard_edge_degrees": float(p.get("hard_edge_degrees", 90.0)),
            "min_crease": float(p.get("min_crease", 2.0)),
            "sharp_edges_file": p.get("sharp_edges"),
            "parameterizations": len(_sharp.STATE.get("calls", [])),
            "sharp_edges_locked": int(sum(c["sharp_edges_locked"] for c in _sharp.STATE.get("calls", []))),
            "sharp_chains_locked": int(sum(c["sharp_chains_locked"] for c in _sharp.STATE.get("calls", []))),
            "marked_edges_mapped": int(sum(c["marked_edges_mapped"] for c in _sharp.STATE.get("calls", []))),
            "per_parameterization": list(_sharp.STATE.get("calls", [])),
        }
        (out / "report.json").write_text(json.dumps(report, indent=1, default=float) + "\n")
        log(f"failed: all {n_comp} components failed; wrote {out / 'report.json'}")
        return report

    merged_qv = np.vstack(all_qv)
    merged_q = np.vstack(all_q)
    h_global = float(np.sqrt(total_area / max(int(p["target_quads"]), 1)))
    reference = quadtopo.TriangleField(vertices, triangles, directions)
    loops = remesh.edge_loops(merged_qv, merged_q)
    from lcqremesh.mesh.proximity import surface_query
    query = surface_query(Trimesh(vertices, triangles, process=False))
    nearest = lambda points: query.on_surface(points)[2]  # noqa: E731
    report = {
        "mesh": str(mesh_path), "field": str(field_path), "field_frame": frame,
        "components": int(n_comp), "components_succeeded": len(comp_reports),
        "components_failed": len(comp_failures), "component_reports": comp_reports[:20],
        "component_failures": comp_failures[:20],
        "edge_length": h_global, "quads": int(len(merged_q)), "vertices": int(len(merged_qv)),
        "unused_vertices": total_unused,
        "closed_edge_loops": loops["closed_loops"], "loop_edge_fraction": loops["loop_edge_fraction"],
        "loop_families": loops["families"], "variety": remesh.variety(loops["families"], **p["variety"]),
        "irregular_vertices": loops["irregular_vertices"], "valences": loops["valences"],
        "quality": remesh.quality(merged_qv, merged_q, reference, nearest),
        "uncovered_area": remesh.uncovered_area(vertices, triangles, merged_qv, merged_q, h_global),
        "rings_round_holes": [],
        "refined_area": float(refined_area_sum / total_area) if total_area > 0 else 0.0,
        "untangled_vertices": total_untangled,
        "field_change_mean_degrees": float(fc_area_weighted / fc_area_total) if fc_area_total > 0 else 0.0,
        "singularities": {"input": sing_in_sum, "used": sing_used_sum},
        "seconds": round(time.time() - started, 1),
    }
    out.mkdir(parents=True, exist_ok=True)
    quadtopo.write_obj(out / "quads.obj", merged_qv, merged_q,
                       f"Weft/LCQRemesh: {len(merged_q)} quads, {loops['closed_loops']} closed edge loops ({len(comp_reports)}/{n_comp} components)")
    np.savez_compressed(out / "field.npz", direction_u=reference.u,
                        singular_vertices=np.array(sorted(reference.singular_vertices())),
                        vertices=reference.vertices, faces=reference.faces, floor=np.zeros(0))
    report["sharp_lock"] = {
        "hard_edge_degrees": remesh.HARD_EDGE_DEGREES if remesh.HARD_EDGE_SETTINGS["degrees"] is None else float(remesh.HARD_EDGE_SETTINGS["degrees"]),
        "min_crease": remesh.MIN_CREASE if remesh.HARD_EDGE_SETTINGS["min_crease"] is None else float(remesh.HARD_EDGE_SETTINGS["min_crease"]),
        "sharp_edges_file": _sharp.STATE.get("source"),
        "parameterizations": len(_sharp.STATE.get("calls", [])),
        "sharp_edges_locked": int(sum(c["sharp_edges_locked"] for c in _sharp.STATE.get("calls", []))),
        "sharp_chains_locked": int(sum(c["sharp_chains_locked"] for c in _sharp.STATE.get("calls", []))),
        "marked_edges_mapped": int(sum(c["marked_edges_mapped"] for c in _sharp.STATE.get("calls", []))),
        "per_parameterization": list(_sharp.STATE.get("calls", [])),
    }
    (out / "report.json").write_text(json.dumps(report, indent=1, default=float) + "\n")
    log(f"merged {len(comp_reports)}/{n_comp} components: {len(merged_q)} quads, {loops['closed_loops']} closed edge loops "
        f"(variety {report['variety']:.1f}), {loops['irregular_vertices']} singularities, "
        f"{report['quality']['inverted_quads']} inverted, {100 * report['uncovered_area']:.1f}% uncovered")
    return report
