# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``blinder_sculpt``: apply an ordered op list to vertex positions.

This unit has smooth (laplacian, taubin), detail_smooth (frequency_split),
inflate (amount_m or volume_pct), and symmetrize. Shape ops draw, offset, grab,
scale_region, rotate, twist, bend, flatten, fill, scrape, relax, and blob are
in ``shape.py``. Procedural detail ops noise_displace, scatter_stamp, wear,
and pattern are in ``detail.py``. A call-level symmetry
mirrors each op's region field before the op runs, then mirrors that op's
displacement the same way. Optional ``layer`` stores the call on a named
sculpt layer. There is no remove_floaters. ``fit_silhouette`` pushes vertices
toward calibrated silhouette masks and refuses a step whose IoU got worse.
``device`` is auto (default), cpu, cuda, or mps. cpu is the numpy path in
this process. cuda and mps run smooth, detail_smooth, inflate,
fit_silhouette, clay, crease, pinch, offset, grab, scale_region, rotate,
twist, bend, flatten, draw, fill, scrape, relax, blob, noise_displace,
scatter_stamp, wear, pattern, fit_mesh, and stroke in the external helper.
fit_silhouette there is the differentiable soft-silhouette step, re-scored
on cpu before commit.
symmetrize, match_measurements, and match_volume stay on cpu.
fit_mesh on cuda or mps runs the closest-point search and the chamfer goal
loop in the helper. cpu, and auto with no helper, keep the numpy fit_mesh.
stroke on cuda or mps loads the brush on the host and runs the dabs in the helper.
auto uses the helper when sculpt_accel is configured and otherwise stays on
cpu with a warning. cpu, and auto with no helper, keep the distance-field
fit_silhouette. ``async`` true on a helper run returns ``job_id`` and does not write
the mesh; ``blinder_sculpt_job`` commits it later. cpu, and auto with no
accelerator, stay synchronous and do not return a job id. A checkpoint is
pushed through the worker before positions are written, unless the call is a
dry_run or checkpoint is false. Names stay within 63 UTF-8 bytes.

``timeout_s`` starts when the call starts. The cpu path has no queue, so
``queued_ms`` is 0. A helper run reports the provider queue time.

Optional ``renders`` draws ``heatmap_disp`` and ``mask:<name>`` through the
attribute render. Omitting it leaves the result without a ``renders`` key.
"""

from __future__ import annotations

import hashlib
import time

import numpy as np

from . import accel, stats as stats_mod
# sculpt.layers is the tool function, so it shadows this module on the package.
from .layers import absorb_base, has_layers, parse_call_layer, sculpt_origin, store_displacement
from .guards import clamp_foldovers, foldover_detail, hold_vertices, limit_displacement, parse_guards
from .mesh import bbox_of, from_object
from .ops import OP_NAMES, apply_op
from .regions import InputError, evaluate, require_some
from .renders import check_renders, execute_renders, parse_renders
from .measure import _lookup
from .symmetry import mirror_motion, refresh_after, resolve_symmetry

DESCRIPTION = (
    "Apply an ordered list of sculpt ops to one mesh's vertex positions. "
    "Ops: smooth, detail_smooth, inflate, symmetrize, fit_silhouette, match_measurements, match_volume, fit_mesh, clay, crease, pinch, stroke, "
    "draw, offset, grab, scale_region, rotate, twist, bend, flatten, fill, scrape, relax, blob, "
    "noise_displace, scatter_stamp, wear, pattern, mirror_copy, and break_symmetry. "
    "Optional layer stores this call's net displacement (final positions minus the positions the op started from) "
    "as the float vector attribute .sculpt_layer_<name> and leaves the mesh at the evaluated stack. "
    "The op starts from the current evaluated mesh. "
    "When layer names an existing layer, the op starts from the stack with that layer removed and replaces its displacement. "
    "Omit layer and positions are written with no layer attribute. "
    "A later sculpt without layer uses the current evaluated mesh as its base; editing a layer does not move that base. "
    "No remove_floaters in this unit. "
    "mirror_copy copies matched vertices from one side of a mirror plane onto the other. "
    "direction is +to- (default) or -to+. "
    "break_symmetry applies a seeded offset of amount_m on one side of axis x, y, or z. "
    "device is auto (default), cpu, cuda, or mps. "
    "cpu is numpy in this process and does not start a provider. "
    "cuda and mps run smooth, detail_smooth, inflate, fit_silhouette, clay, crease, pinch, "
    "offset, grab, scale_region, rotate, twist, bend, flatten, draw, fill, scrape, relax, blob, "
    "noise_displace, scatter_stamp, wear, pattern, fit_mesh, and stroke "
    "in the sculpt_accel helper "
    "from /etc/blinder/sculpt_accel.json. "
    "fit_silhouette on cuda or mps is a differentiable soft-silhouette step and is re-scored with project_silhouette before it is committed. "
    "A worse step is still GOAL_WORSE. Iterations stay capped at 30. "
    "cpu, and auto with no helper, keep the distance-field fit_silhouette. "
    "symmetrize, match_measurements, and match_volume stay on cpu. "
    "fit_mesh on cuda or mps runs the closest-point search and the chamfer goal loop in the helper. "
    "cpu, and auto with no helper, keep the numpy fit_mesh. "
    "stroke on cuda or mps loads the brush on the host and runs the dabs in the helper. "
    "auto uses that helper when it is configured, otherwise cpu, and warns DEVICE_FALLBACK. "
    "An unconfigured cuda or mps returns DEPENDENCY_MISSING and does not move the mesh. "
    "async true on a helper run returns job_id and does not write the mesh until blinder_sculpt_job result. "
    "cpu, and auto with no accelerator, stay synchronous and do not return a job_id. "
    "A synchronous helper mismatch is BASE_CHANGED. The job result mismatch is EPOCH_MISMATCH. "
    "queued_ms is 0 on the cpu path. "
    "dry_run computes stats and writes nothing, and does not create or change a layer. "
    "checkpoint defaults to true when dry_run is false: a memfile undo step is pushed before the write. "
    "The name is the checkpoint string, or sculpt:<request_id>, or sculpt. It must be at most 63 UTF-8 bytes. "
    "on_error is abort (default) or skip_op. skip_op skips an op whose region matches 0 vertices and continues. "
    "Any other bad parameter aborts with the mesh unchanged. "
    "guards.keep_out is a region that stays bit-equal to the start. "
    "guards.max_displacement_m limits distance from the positions at the start of the call. "
    "A new foldover is a fan-triangle whose normal flips relative to those start positions (dot < -1e-6) "
    "or a triangle that collapses. Vertices of that face are scaled back until it is clean. "
    "Other vertices keep the step. A thin fin does not shrink the rest of the inflate. "
    "smooth.method is laplacian (default) or taubin. "
    "laplacian is p + lambda * (umbrella(p) - p), repeated iterations times. lambda defaults to 0.5 and is in -1..1. "
    "taubin repeats a lambda step and a mu step. mu defaults to -0.53 and is in -1..1. iterations defaults to 1 and is an integer 1..64. "
    "detail_smooth.method is frequency_split. cutoff is metres or {rel: fraction of the bounding-box diagonal}. "
    "The low-pass uses n = min(64, round((cutoff / mean_edge_m)^2)) umbrella steps; n = 0 leaves positions unchanged. "
    "strength 1 keeps the low-pass, strength 0 keeps the input. More than 64 steps warns SMOOTH_CAPPED. "
    "inflate takes exactly one of amount_m (metres, signed) or volume_pct. "
    "Movement is along one-ring smoothed normals, flipped so a positive distance increases signed volume. "
    "volume_pct bisects that distance until signed volume is before * (1 + volume_pct / 100). "
    "clay, crease, pinch, and stroke take lengths in metres. "
    "clay builds toward a plane by amount_m. plane is local_avg (default) or {point, normal}. "
    "accumulate false does not cross that plane. accumulate true adds amount_m along the normal. "
    "A clay path is a strip of radius_m. The mask is the falloff of distance to the path (smooth by default). "
    "crease requires path, radius_m, and depth_m. pinch requires path, radius_m, and pinch. "
    "profile is v, round, u, or {points: [[t, weight], ...]}. t is 0 on the path and 1 at the radius. "
    "pinch is the fraction of the lateral offset removed. depth_m moves along the vertex normal. "
    "sharp_edge true squeezes the profile into the inner quarter of the radius. "
    "stroke loads a brush JSON file: brush is the name, directory is the caller's brush directory. "
    "path is a list of [x, y, z]. radius_m overrides the brush falloff radius. "
    "spacing is a fraction of the diameter (default 0.25, greater than 0 and at most 8). "
    "A path shorter than spacing times the diameter is one stamp at the midpoint. "
    "Stamp u = 0.5 + dot(p - center, tangent) / (2R), v = 0.5 + dot(p - center, bitangent) / (2R). "
    "bitangent is normalize(cross(normal, tangent)). The alpha is bilinear, row 0 at v = 0. "
    "constant falloff is 1 inside the disk. Clay on a flat mesh then moves by amount_m times that dab. "
    "An unknown brush name is INVALID_PARAM and lists the names in the directory. The mesh is not written. "
    "draw takes amount_m (metres, signed) and optional dir. "
    "dir is normal (default, the area-weighted vertex normal), avg_normal, or [x, y, z]. "
    "Negative amount_m carves. On a flat grid the default dir moves z by amount_m. "
    "offset takes vector and amount_m and pushes along the unit vector by amount_m. "
    "grab takes delta, or from and to, where the delta is to minus from. "
    "mode rigid (default) translates every vertex in the region by that vector, so relative positions stay the same. "
    "mode elastic scales the delta by the region weight: the centre moves by the full delta and a vertex outside the falloff stays put. "
    "scale_region takes pivot (centroid or [x, y, z]) and scale (a number or [x, y, z]). "
    "frame is object (default) or region_pca. region_pca scales in the region's principal axes, longest first. "
    "A planar rectangle scaled by 2 on that long axis doubles the long extent and keeps the short axis. "
    "rotate takes angle_deg, axis, and pivot. A positive angle is right-handed: 90 degrees about +Z takes +X to +Y. "
    "twist takes angle_deg, axis, and pivot. "
    "The angle grows with signed distance along the axis, from 0 on the pivot plane to angle_deg at the farthest weighted vertex. "
    "profile is linear (default), smooth, constant, or {points: [[t, factor], ...]}. "
    "A 90 degree twist about +Z takes the far end of a +Z line offset on +X onto +Y and leaves the pivot end unrotated. "
    "bend takes angle_deg, axis, and pivot and bends the region into a circular arc of that angle. "
    "The spine is the principal direction perpendicular to the axis. "
    "180 degrees about +Y bends a centered +X segment into a semicircle in the XZ plane, bulging toward -Z, with radius length/pi. "
    "flatten takes plane and amount. plane is fit (default, the least-squares plane of the weighted vertices) or {point, normal}. "
    "amount is 0..1 and defaults to 1. amount 1 puts every weighted vertex on the plane. "
    "fill takes level surround (default) and optional max_depth_m. "
    "A vertex below the plane of its neighbours is raised onto that plane. A vertex already above its neighbours stays. "
    "scrape takes optional plane (surround, the default, or {point, normal}) and optional max_depth_m. "
    "A vertex above the neighbour plane is lowered onto it. A vertex already below its neighbours stays. "
    "relax takes mode tangential and optional iterations (default 1, an integer 1..64). "
    "Each step slides a vertex toward the umbrella centre in the plane perpendicular to the vertex normal. "
    "A spike on a flat grid loses its lateral offset and keeps its z. "
    "blob takes amount_m and roundness 0..1 (default 0). "
    "roundness 0 matches inflate: the same smoothed-normal displacement by amount_m. "
    "roundness 1 moves each weighted vertex onto the sphere whose centre is the weighted centroid "
    "and whose radius is the maximum distance from that centroid to a weighted vertex. "
    "In between, the two displacements are blended. "
    "noise_displace takes amplitude_m and wavelength_m in metres, and an integer seed (default 0). "
    "It moves each vertex by amplitude_m times a value in [-1, 1] along the vertex normal. "
    "That value is a hash of the seed and the lattice cell of size wavelength_m that contains the vertex. "
    "The same seed on the same positions writes the same result. "
    "scatter_stamp takes count (an integer >= 1), radius_m, amount_m, and an integer seed (default 0). "
    "It adds count smooth bumps of height amount_m inside radius_m of seeded surface vertices, along the normal, "
    "and does not change connectivity. "
    "wear takes depth_m in metres. "
    "A vertex is convex when its one-ring centroid lies inside the tangent plane, past a small epsilon: "
    "dot(vertex - neighbor mean, outward normal) is positive. "
    "Only those vertices move, opposite the outward normal, by depth_m. A concave or flat vertex stays. "
    "pattern takes kind stripes or checker, amplitude_m, wavelength_m, and axis x, y, or z (default x). "
    "stripes is sin(2 * pi * coord / wavelength_m), in [-1, 1], times amplitude_m, along the normal. "
    "checker multiplies amplitude_m by the sign of that sine and the sign of the sine on the next axis "
    "(x then y, y then z, z then x). "
    "All four scale by the region weight and by strength. "
    "Each op may set region (same region keys as blinder_sculpt_measure), strength 0..1 (default 1), and label. "
    "Weight 0 vertices stay bit-equal to the positions at the start of that op. "
    "symmetry is a call argument, not an op key. Omitted or none leaves the region field unchanged. "
    "x, y, and z mirror the field across that axis through the bounding-box centre. "
    "auto_x, auto_y, and auto_z search a normal within 45 degrees of that axis, through the same centre, "
    "and return the chosen plane in stats.symmetry. "
    "{mirror: {plane, tolerance_m, mode}} mirrors across an explicit plane. "
    "plane is x, y, z, or {point, normal}. "
    "mode is both (default), copy_left_to_right, or copy_right_to_left. "
    "Left is the negative side of the unit normal. Right is the positive side. "
    "both takes the max of a vertex weight and its matched partner's weight. "
    "copy_left_to_right writes the partner weight onto matched right vertices and leaves the left unchanged. "
    "copy_right_to_left writes the partner weight onto matched left vertices and leaves the right unchanged. "
    "tolerance_m defaults to 0.001. "
    "A partner is the nearest vertex to the mirrored position (the same search as blinder_sculpt_measure). "
    "Unmatched means that distance is greater than the tolerance. The count is stats.symmetry.unmatched. "
    "After the op, both averages each matched weighted vertex's move with the reflection of its partner's move. "
    "copy_left_to_right and copy_right_to_left replace the destination side's move with that reflection. "
    "Weight 0 vertices are not moved by this. "
    "stats.symmetry describes the positions at the start of the call, before any op moves them. "
    "radial is {axis, count} with count >= 2 and axis X, Y, or Z. It replicates the region field and the op displacement by N-fold rotation around the bounding-box centre. "
    "tiled is {axes, step_m} and replicates by periodic translation. "
    "combo composes mirror, radial, and tiled on the existing vertices. "
    "symmetrize takes plane (x, y, z, auto_x, auto_y, auto_z, or {point, normal}) and direction. "
    "direction uses the same three copy modes and defaults to both. Optional tolerance_m defaults to 0.001. "
    "both moves each matched vertex to the midpoint of itself and the reflection of its partner. "
    "copy_left_to_right keeps the left side and moves matched right vertices onto the reflection of their partners. "
    "copy_right_to_left keeps the right side and moves matched left vertices onto the reflection of their partners. "
    "The per-op asymmetry report has max_error_m and mean_error_m before and after that blend. "
    "Unmatched vertices are not moved. "
    "fit_silhouette moves a region toward reference masks from 1 to 8 calibrated views. "
    "Each view is {mask, projection} with a full-rank 3x4 world-to-pixel matrix, the same projection project_silhouette uses. "
    "The push samples a numpy signed distance transform of the mask at the projected vertices. "
    "iterations defaults to 30 and is an integer from 1 to 30. "
    "Loss is 1 minus the mean silhouette IoU across the views, and each attempted iteration reports that loss. "
    "A step whose silhouette IoU is worse is refused with code GOAL_WORSE, and the positions of that step stay unchanged. "
    "allow_worse must be boolean true to commit a worse step. "
    "On cuda or mps, with sculpt_accel configured, the same op runs the differentiable step in the helper instead of the distance-field push. "
    "match_measurements moves the mesh until each requested measurement matches its target. "
    "measurements is a list of {girth: {target_m, axis}}. axis is x, y, or z and defaults to z. "
    "Girth is 2*pi times the mean radial distance from that axis, in metres, measured from the mesh. "
    "An axis-aligned cylinder whose vertices lie at radius r has girth 2*pi*r. "
    "match_volume takes volume_m3 and scales the mesh until the signed volume matches it within 0.1 percent. "
    "Connectivity does not change. "
    "fit_mesh takes target, the name of another mesh, and moves this mesh toward it. "
    "The loss is the mean chamfer distance in metres: 0.5 * (mean source-to-target + mean target-to-source), "
    "the same chamfer as blinder_mesh_compare. "
    "These goal ops use iterations from 1 to 30, default 30. "
    "A step is committed only when the loss improves. "
    "A worse step is refused with code GOAL_WORSE, the message names the loss, and the positions of that step stay unchanged. "
    "allow_worse must be boolean true to commit a worse step. "
    "The returned stats are displacement (max_m, mean_m, verts_moved), volume (before_m3, after_m3, delta_m3, volume_valid), "
    "foldovers.new, and band_energy of the whole mesh at a cutoff of one mean edge (before_rms_m, after_rms_m). "
    "determinism.base_hash is the float64 positions before the call. result_hash is the positions that were or would be written. "
    "seed is echoed and does not change these ops. epoch is 0 because connectivity does not change. "
    "Errors are {ok: false, error: {code, message, path, details}}. "
    "Worked example for a ribbed capsule torso: detail_smooth with method frequency_split, cutoff 0.045 metres, and strength 1, "
    "then inflate with volume_pct 15. "
    "The 1-4 cm band drops by at least 80 percent, the band above 10 cm stays within 5 percent, and torso volume rises 15 percent. "
    "Optional renders is a list of {mode, path, w, h}. "
    "mode heatmap_disp writes a temporary float point attribute of displacement length in metres and renders it with mode attribute. "
    "If the mesh has .sculpt_base, the length is the distance from that base. "
    "Otherwise it is the length of the enabled .sculpt_layer_* vectors times strength. If neither exists, the length is 0. "
    "The temporary attribute is removed before the call returns. The render does not move positions. "
    "mode mask:<name> renders the float mask .sculpt_mask_<name> with mode attribute and does not copy it. "
    "Omitted attribute_range stretches that mask's own min and max across the palette. "
    "attribute_palette is gray (default), turbo, or diverging. "
    "attribute_range is [min, max]: metres for displacement, and [0, 1] for a mask when it is omitted. "
    "An unknown mode is INVALID_PARAM and lists heatmap_disp and mask:<name>. "
    "When renders is omitted, the result has no renders key."
)

_TOP_KEYS = (
    "object",
    "ops",
    "guards",
    "dry_run",
    "checkpoint",
    "request_id",
    "on_error",
    "seed",
    "symmetry",
    "layer",
    "device",
    "async",
    "renders",
)


def _helper_job(async_requested: bool, plan, ops) -> bool:
    """True when this call should return a job id instead of waiting."""
    if async_requested is not True or plan.hardware is None:
        return False
    return any(isinstance(item, dict) and item.get("op") in accel.ACCEL_OPS for item in ops)


def _hash_positions(positions: np.ndarray) -> str:
    data = np.ascontiguousarray(positions, dtype=np.float64)
    return hashlib.sha256(data.tobytes()).hexdigest()


def _checkpoint_name(checkpoint, request_id) -> str:
    if isinstance(checkpoint, str):
        name = checkpoint
    elif isinstance(request_id, str) and request_id:
        name = "sculpt:" + request_id
    else:
        name = "sculpt"
    size = len(name.encode("utf-8"))
    if not name or size > 63:
        raise InputError(
            "INVALID_PARAM",
            "checkpoint name must be 1 to 63 UTF-8 bytes.",
            "checkpoint",
            {"bytes": size},
        )
    return name


def _want_checkpoint(dry_run: bool, checkpoint) -> bool:
    if dry_run or checkpoint is False:
        return False
    return True


def _stats(original: np.ndarray, final: np.ndarray, mesh, mirrored) -> dict:
    report = {
        "displacement": stats_mod.displacement(original, final),
        "volume": stats_mod.volume_change(original, final, mesh.triangles, mesh.closed),
        "foldovers": stats_mod.foldovers(original, final, mesh.triangles),
        "band_energy": stats_mod.band_energy(original, final, mesh),
    }
    if mirrored is not None:
        report["symmetry"] = mirrored.stats()
    return report


def _weights(spec, mesh, obj, keep_out, path: str, mirrored) -> np.ndarray:
    weights = np.ones((mesh.vertex_count,), dtype=np.float64)
    if "region" in spec:
        region = evaluate(spec["region"], mesh, obj, mesh.diagonal_m, f"{path}.region")
        require_some(region, f"{path}.region")
        weights *= region
    if mirrored is not None:
        weights = mirrored.mirror_weights(weights)
    if keep_out is not None:
        held = evaluate(keep_out, mesh, obj, mesh.diagonal_m, "guards.keep_out")
        weights[held > 0.0] = 0.0
    return weights


def _output_positions(original_f32: np.ndarray, original_f64: np.ndarray, final_f64: np.ndarray) -> np.ndarray:
    changed = np.linalg.norm(final_f64 - original_f64, axis=1) > 0.0
    out = np.array(original_f32, dtype=np.float32, copy=True)
    if np.any(changed):
        out[changed] = final_f64[changed]
    return out


def _write(obj, original_f32: np.ndarray, original_f64: np.ndarray, final_f64: np.ndarray) -> None:
    out = _output_positions(original_f32, original_f64, final_f64)
    mesh = obj.data
    mesh.vertices.foreach_set("co", np.ascontiguousarray(out, dtype=np.float32).ravel())
    mesh.update()


def _write_result(obj, original_f32, original, current, layer_name, editing, origin_f32) -> None:
    """Commit positions. The caller already checked the base hash."""
    if layer_name is None and not has_layers(obj):
        _write(obj, original_f32, original, current)
    elif layer_name is None:
        written = _output_positions(original_f32, original, current)
        absorb_base(obj, original_f32, written)
    else:
        written = _output_positions(origin_f32, original, current)
        store_displacement(obj, origin_f32, written, layer_name, editing)


def _retarget(mesh, positions_f32: np.ndarray) -> None:
    """Point a MeshArrays at edit-start coordinates. Connectivity stays put."""
    mesh.positions = np.ascontiguousarray(positions_f32, dtype=np.float64)
    counts = np.diff(mesh.offsets)
    if mesh.neighbors.size:
        src = np.repeat(np.arange(mesh.vertex_count, dtype=np.int32), counts)
        mesh.edge_lengths = np.linalg.norm(mesh.positions[mesh.neighbors] - mesh.positions[src], axis=1)
        mesh.mean_edge_m = float(mesh.edge_lengths.mean())
    else:
        mesh.mean_edge_m = 0.0
    mesh._adj = None
    low, high, diagonal = bbox_of(mesh.positions)
    mesh.bbox_min = low
    mesh.bbox_max = high
    mesh.diagonal_m = diagonal


def _read_f32(obj) -> np.ndarray:
    count = len(obj.data.vertices)
    coords = np.empty((count, 3), dtype=np.float32)
    if count:
        obj.data.vertices.foreach_get("co", coords.ravel())
    return coords


def run(
    worker,
    object: str,
    ops=None,
    guards=None,
    dry_run: bool = False,
    checkpoint=None,
    request_id=None,
    on_error: str = "abort",
    seed: int = 0,
    symmetry=None,
    layer=None,
    device: str = "auto",
    renders=None,
    **extra,
):
    """Apply ``ops`` to ``object``. Returns the envelope, or ``{ok: false, error}``."""
    started = time.perf_counter()
    try:
        async_requested = extra.pop("async", False)
        if not isinstance(async_requested, bool):
            raise InputError("INVALID_PARAM", "async must be a boolean.", "async", {})
        if extra:
            unknown = sorted(extra)
            raise InputError(
                "INVALID_PARAM",
                f"Unknown key {unknown[0]!r}. Valid keys: {list(_TOP_KEYS)}.",
                unknown[0],
                {"valid_keys": list(_TOP_KEYS), "unknown": unknown},
            )
        if not isinstance(dry_run, bool):
            raise InputError("INVALID_PARAM", "dry_run must be a boolean.", "dry_run", {})
        if on_error not in ("abort", "skip_op"):
            raise InputError(
                "INVALID_PARAM",
                "on_error must be abort or skip_op.",
                "on_error",
                {"valid": ["abort", "skip_op"]},
            )
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise InputError("INVALID_PARAM", "seed must be an integer.", "seed", {})
        if request_id is not None and (not isinstance(request_id, str) or not request_id):
            raise InputError("INVALID_PARAM", "request_id must be a non-empty string.", "request_id", {})
        if checkpoint is not None and not isinstance(checkpoint, (bool, str)):
            raise InputError(
                "INVALID_PARAM",
                "checkpoint must be a boolean or a string of at most 63 UTF-8 bytes.",
                "checkpoint",
                {},
            )
        if not isinstance(ops, list) or not ops:
            raise InputError("INVALID_PARAM", "ops must be a non-empty list.", "ops", {"valid_ops": list(OP_NAMES)})
        render_requests = parse_renders(renders)
        plan = accel.plan_device(device, getattr(worker, "providers", None))
        if plan.error is not None:
            return plan.error
        layer_name = parse_call_layer(layer)
        obj = _lookup(object, "object")
        if render_requests is not None:
            check_renders(obj, render_requests)
        mesh = from_object(obj)
        origin_f32 = None
        editing = False
        if layer_name is not None:
            origin_f32, editing = sculpt_origin(obj, layer_name)
            if editing:
                _retarget(mesh, origin_f32)
        mirrored = resolve_symmetry(symmetry, mesh, "symmetry")
        original = np.array(mesh.positions, dtype=np.float64, copy=True)
        keep_out, max_m = parse_guards(guards, mesh.diagonal_m)
        if _want_checkpoint(dry_run, checkpoint):
            _checkpoint_name(checkpoint, request_id)
        current = original.copy()
        start_f32 = _read_f32(obj) if plan.hardware else None
        warnings = []
        if plan.warning is not None:
            warnings.append(plan.warning)
        tripped = []
        accel_ran = False
        queued_ms = 0
        per_op = []
        held = None
        if keep_out is not None:
            held_weights = evaluate(keep_out, mesh, obj, mesh.diagonal_m, "guards.keep_out")
            held = held_weights > 0.0
        if _helper_job(async_requested, plan, ops):
            from . import jobs

            if render_requests is not None:
                raise InputError(
                    "INVALID_PARAM",
                    "renders runs after the ops write the mesh. async true on a helper run returns before that.",
                    "renders",
                    {},
                )
            return jobs.launch(
                worker=worker,
                pool=worker.providers,
                obj=obj,
                ops=ops,
                mesh=mesh,
                original=original,
                start_f32=start_f32,
                hardware=plan.hardware,
                warnings=warnings,
                keep_out=keep_out,
                max_m=max_m,
                held=held,
                mirrored=mirrored,
                dry_run=dry_run,
                checkpoint=checkpoint,
                request_id=request_id,
                seed=seed,
                layer_name=layer_name,
                editing=editing,
                origin_f32=origin_f32,
                on_error=on_error,
                started=started,
            )
        limited_total = 0
        for index, spec in enumerate(ops):
            path = f"ops[{index}]"
            op_started = time.perf_counter()
            name = spec.get("op") if isinstance(spec, dict) else None
            try:
                weights = _weights(spec if isinstance(spec, dict) else {}, mesh, obj, keep_out, path, mirrored)
                if plan.hardware and isinstance(spec, dict) and spec.get("op") in accel.ACCEL_OPS:
                    proposed, warning, info, waited = accel.apply(
                        worker.providers, plan.hardware, spec, current, mesh, weights, path, obj
                    )
                    accel_ran = True
                    queued_ms += waited
                else:
                    proposed, warning, info = apply_op(spec, current, mesh, weights, path, obj)
            except InputError as exc:
                if on_error == "skip_op" and exc.code == "REGION_EMPTY":
                    warnings.append({"code": exc.code, "message": exc.message, "path": exc.path})
                    per_op.append({
                        "index": index,
                        "op": name if isinstance(name, str) else "",
                        "elapsed_ms": int(round((time.perf_counter() - op_started) * 1000)),
                        "verts_affected": 0,
                        "max_disp_m": 0.0,
                        "skipped": True,
                        "warnings": [{"code": exc.code, "message": exc.message}],
                    })
                    continue
                raise
            proposed, limited = limit_displacement(original, proposed, max_m)
            limited_total += limited
            proposed, scale = clamp_foldovers(original, current, proposed, mesh.triangles)
            proposed = hold_vertices(original, proposed, held)
            if mirrored is not None:
                proposed = mirror_motion(current, proposed, weights, mirrored)
            if scale < 1.0 - 1e-6:
                tripped.append({
                    "guard": "foldover",
                    "detail": foldover_detail(index, scale),
                    "action": "clamped",
                })
            if warning is not None:
                warnings.append({"path": path, **warning})
            affected = int(np.count_nonzero(weights > 0.0))
            entry = {
                "index": index,
                "op": spec["op"],
                "elapsed_ms": int(round((time.perf_counter() - op_started) * 1000)),
                "verts_affected": affected,
                "max_disp_m": stats_mod.step_max(current, proposed),
            }
            label = spec.get("label") if isinstance(spec, dict) else None
            if isinstance(label, str) and label:
                entry["label"] = label
            if warning is not None:
                entry["warnings"] = [warning]
            from .fit import copy_goal_fields

            if not copy_goal_fields(entry, info) and info is not None:
                if spec.get("op") in ("symmetrize", "mirror_copy"):
                    entry["asymmetry"] = refresh_after(info, proposed)
                elif spec.get("op") == "break_symmetry":
                    entry["break_symmetry"] = info
            per_op.append(entry)
            current = proposed
        if limited_total:
            tripped.append({
                "guard": "max_displacement_m",
                "detail": f"{limited_total} vertex limits applied at {max_m} m from the start positions.",
                "action": "clamped",
            })
        if held is not None and int(np.count_nonzero(held)):
            tripped.append({
                "guard": "keep_out",
                "detail": f"{int(np.count_nonzero(held))} vertices held at their start positions.",
                "action": "clamped",
            })
        ran = any(not item.get("skipped") for item in per_op)
        checkpoint_info = None
        committed = False
        if ran and not dry_run:
            if accel_ran:
                live = _read_f32(obj)
                if start_f32 is None or not accel.base_unchanged(start_f32, live):
                    return accel.base_changed_error(
                        _hash_positions(original),
                        _hash_positions(np.ascontiguousarray(live, dtype=np.float64)),
                    )
            if _want_checkpoint(dry_run, checkpoint):
                name = _checkpoint_name(checkpoint, request_id)
                checkpoint_info = worker._create_checkpoint(name)
            original_f32 = _read_f32(obj)
            _write_result(obj, original_f32, original, current, layer_name, editing, origin_f32)
            committed = True
        elapsed_ms = int(round((time.perf_counter() - started) * 1000))
        payload = {
            "ok": True,
            "request_id": request_id,
            "committed": committed,
            "epoch": 0,
            "device": (
                {
                    "used": plan.hardware,
                    "name": plan.hardware,
                    "queued_ms": queued_ms,
                    "elapsed_ms": elapsed_ms,
                }
                if accel_ran
                else {
                    "used": "cpu",
                    "name": "cpu",
                    "queued_ms": 0,
                    "elapsed_ms": elapsed_ms,
                    "threads": 1,
                }
            ),
            "determinism": {
                "seed": seed,
                "base_hash": _hash_positions(original),
                "result_hash": _hash_positions(current),
            },
            "stats": _stats(original, current, mesh, mirrored),
            "per_op": per_op,
            "warnings": warnings,
            "guards": {"tripped": tripped},
            "checkpoint": checkpoint_info,
        }
        if layer_name is not None:
            payload["layer"] = layer_name
        if render_requests is not None:
            payload["renders"] = execute_renders(obj, render_requests)
        return payload
    except InputError as exc:
        return exc.as_dict()
