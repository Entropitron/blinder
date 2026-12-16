# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``blinder_sculpt``: apply an ordered op list to vertex positions.

This unit has smooth (laplacian, taubin), detail_smooth (frequency_split), and
inflate (amount_m or volume_pct). There are no layers, no symmetry, and no
remove_floaters. The device is always cpu. A checkpoint is pushed through the
worker before positions are written, unless the call is a dry_run or
checkpoint is false. Names stay within 63 UTF-8 bytes.

``timeout_s`` starts when the call starts. There is no queue, so ``queued_ms``
is 0.
"""

from __future__ import annotations

import hashlib
import time

import numpy as np

from . import stats as stats_mod
from .guards import clamp_foldovers, hold_vertices, limit_displacement, parse_guards
from .mesh import from_object
from .ops import apply_op
from .regions import InputError, evaluate, require_some
from .measure import _lookup

DESCRIPTION = (
    "Apply an ordered list of sculpt ops to one mesh's vertex positions. "
    "Ops: smooth, detail_smooth, inflate. No layers, no symmetry, and no remove_floaters in this unit. "
    "Device is always cpu. queued_ms is 0. "
    "dry_run computes stats and writes nothing. "
    "checkpoint defaults to true when dry_run is false: a memfile undo step is pushed before the write. "
    "The name is the checkpoint string, or sculpt:<request_id>, or sculpt. It must be at most 63 UTF-8 bytes. "
    "on_error is abort (default) or skip_op. skip_op skips an op whose region matches 0 vertices and continues. "
    "Any other bad parameter aborts with the mesh unchanged. "
    "guards.keep_out is a region that stays bit-equal to the start. "
    "guards.max_displacement_m limits distance from the positions at the start of the call. "
    "A new foldover is a fan-triangle whose normal flips relative to those start positions (dot < -1e-6) "
    "or a triangle that collapses. The step is scaled down until there is no new foldover. "
    "smooth.method is laplacian (default) or taubin. "
    "laplacian is p + lambda * (umbrella(p) - p), repeated iterations times. lambda defaults to 0.5 and is in -1..1. "
    "taubin repeats a lambda step and a mu step. mu defaults to -0.53 and is in -1..1. iterations defaults to 1 and is an integer 1..64. "
    "detail_smooth.method is frequency_split. cutoff is metres or {rel: fraction of the bounding-box diagonal}. "
    "The low-pass uses n = min(64, round((cutoff / mean_edge_m)^2)) umbrella steps; n = 0 leaves positions unchanged. "
    "strength 1 keeps the low-pass, strength 0 keeps the input. More than 64 steps warns SMOOTH_CAPPED. "
    "inflate takes exactly one of amount_m (metres, signed) or volume_pct. "
    "Movement is along one-ring smoothed normals, flipped so a positive distance increases signed volume. "
    "volume_pct bisects that distance until signed volume is before * (1 + volume_pct / 100). "
    "Each op may set region (same region keys as blinder_sculpt_measure), strength 0..1 (default 1), and label. "
    "Weight 0 vertices stay bit-equal to the positions at the start of that op. "
    "The returned stats are displacement (max_m, mean_m, verts_moved), volume (before_m3, after_m3, delta_m3, volume_valid), "
    "foldovers.new, and band_energy of the whole mesh at a cutoff of one mean edge (before_rms_m, after_rms_m). "
    "determinism.base_hash is the float64 positions before the call. result_hash is the positions that were or would be written. "
    "seed is echoed and does not change these ops. epoch is 0 because connectivity does not change. "
    "Errors are {ok: false, error: {code, message, path, details}}."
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
)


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


def _weights(spec, mesh, obj, keep_out, path: str) -> np.ndarray:
    weights = np.ones((mesh.vertex_count,), dtype=np.float64)
    if "region" in spec:
        region = evaluate(spec["region"], mesh, obj, mesh.diagonal_m, f"{path}.region")
        require_some(region, f"{path}.region")
        weights *= region
    if keep_out is not None:
        held = evaluate(keep_out, mesh, obj, mesh.diagonal_m, "guards.keep_out")
        weights[held > 0.0] = 0.0
    return weights


def _write(obj, original_f32: np.ndarray, original_f64: np.ndarray, final_f64: np.ndarray) -> None:
    changed = np.linalg.norm(final_f64 - original_f64, axis=1) > 0.0
    out = np.array(original_f32, dtype=np.float32, copy=True)
    if np.any(changed):
        out[changed] = final_f64[changed]
    mesh = obj.data
    mesh.vertices.foreach_set("co", np.ascontiguousarray(out, dtype=np.float32).ravel())
    mesh.update()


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
    **extra,
):
    """Apply ``ops`` to ``object``. Returns the envelope, or ``{ok: false, error}``."""
    started = time.perf_counter()
    try:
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
            raise InputError("INVALID_PARAM", "ops must be a non-empty list.", "ops", {"valid_ops": ["smooth", "detail_smooth", "inflate"]})
        obj = _lookup(object, "object")
        mesh = from_object(obj)
        original = np.array(mesh.positions, dtype=np.float64, copy=True)
        keep_out, max_m = parse_guards(guards, mesh.diagonal_m)
        if _want_checkpoint(dry_run, checkpoint):
            _checkpoint_name(checkpoint, request_id)
        current = original.copy()
        warnings = []
        tripped = []
        per_op = []
        held = None
        if keep_out is not None:
            held_weights = evaluate(keep_out, mesh, obj, mesh.diagonal_m, "guards.keep_out")
            held = held_weights > 0.0
        limited_total = 0
        for index, spec in enumerate(ops):
            path = f"ops[{index}]"
            op_started = time.perf_counter()
            name = spec.get("op") if isinstance(spec, dict) else None
            try:
                weights = _weights(spec if isinstance(spec, dict) else {}, mesh, obj, keep_out, path)
                proposed, warning = apply_op(spec, current, mesh, weights, path)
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
            if scale < 1.0 - 1e-6:
                tripped.append({
                    "guard": "foldover",
                    "detail": f"ops[{index}] scaled the step to {scale:.6f} to avoid new foldovers.",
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
            if _want_checkpoint(dry_run, checkpoint):
                name = _checkpoint_name(checkpoint, request_id)
                checkpoint_info = worker._create_checkpoint(name)
            original_f32 = _read_f32(obj)
            _write(obj, original_f32, original, current)
            committed = True
        elapsed_ms = int(round((time.perf_counter() - started) * 1000))
        return {
            "ok": True,
            "request_id": request_id,
            "committed": committed,
            "epoch": 0,
            "device": {
                "used": "cpu",
                "name": "cpu",
                "queued_ms": 0,
                "elapsed_ms": elapsed_ms,
                "threads": 1,
            },
            "determinism": {
                "seed": seed,
                "base_hash": _hash_positions(original),
                "result_hash": _hash_positions(current),
            },
            "stats": {
                "displacement": stats_mod.displacement(original, current),
                "volume": stats_mod.volume_change(original, current, mesh.triangles, mesh.closed),
                "foldovers": stats_mod.foldovers(original, current, mesh.triangles),
                "band_energy": stats_mod.band_energy(original, current, mesh),
            },
            "per_op": per_op,
            "warnings": warnings,
            "guards": {"tripped": tripped},
            "checkpoint": checkpoint_info,
        }
    except InputError as exc:
        return exc.as_dict()
