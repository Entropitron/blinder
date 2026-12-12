# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reduce dense, freshly staged game clips. Never remap arbitrary source documents."""

import numpy as np

from .game_buffer import GameBuffer


def _error(path, actual, a, b, u):
    if path == "rotation":
        dot = float(a @ b)
        if dot < 0:
            dot, b = -dot, -b
        if dot < .999999:
            theta = np.arccos(dot)
            value = np.sin((1-u)*theta) * a + np.sin(u*theta) * b
        else:
            value = (1-u) * a + u * b
        value /= np.linalg.norm(value, axis=1, keepdims=True)
        # q and -q are the same orientation. Use chord length for accuracy
        # near zero and convert quaternion half angles to physical degrees.
        chord = np.minimum(np.linalg.norm(actual - value, axis=1), np.linalg.norm(actual + value, axis=1))
        return np.degrees(4 * np.arcsin(np.minimum(1, chord / 2)))
    delta = actual - ((1-u)*a + u*b)
    if path == "translation":
        return np.linalg.norm(delta, axis=1)
    return np.max(np.abs(delta), axis=1)


def _indices(path, times, values, mandatory, tolerance, step):
    """Split the worst offending interval until every original key is within tolerance."""
    keep = np.zeros(len(times), dtype=bool)
    keep[mandatory] = True
    if step:
        # Preserve discontinuities at their original time even under a loose tolerance.
        keep[1:] |= np.any(values[1:] != values[:-1], axis=1)
        return keep, 0.
    data = values.astype(float)
    if path == "rotation":
        lengths = np.linalg.norm(data, axis=1, keepdims=True)
        if np.max(abs(lengths - 1)) > 1e-5:
            raise ValueError("Non-unit rotation in game animation")
        data /= lengths
    widest = 0.
    intervals = list(zip(mandatory, mandatory[1:]))
    while intervals:
        lo, hi = intervals.pop()
        if hi <= lo + 1:
            continue
        u = (times[lo+1:hi, None] - times[lo]) / (times[hi] - times[lo])
        errors = _error(path, data[lo+1:hi], data[lo], data[hi], u)
        index = int(errors.argmax())
        if errors[index] <= tolerance:
            widest = max(widest, float(errors[index]))
            continue
        split = lo + 1 + index
        keep[split] = True
        intervals.extend(((lo, split), (split, hi)))
    return keep, widest


def reduce_keys(path, clips, *, protected_frames=(), translation_m=0., rotation_degrees=0., scale=0., weights=0.):
    buffer = GameBuffer(path)
    doc = buffer.doc
    if any(not ext.startswith(("KHR_materials_", "KHR_texture_", "KHR_lights_punctual"))
           for ext in doc.get("extensionsUsed", [])):
        raise ValueError("Cannot remap this extension during key reduction")
    limits = {"translation": translation_m, "rotation": rotation_degrees, "scale": scale, "weights": weights}
    if not all(np.isfinite(v) and v >= 0 for v in limits.values()):
        raise ValueError("Expected nonnegative finite animation tolerances")
    maxima = dict.fromkeys(limits, 0.)
    before = after = 0
    streams = {}
    # All motion data is tightly packed float32. Use accessor offsets in one
    # untargeted view so short, differently timed tracks don't each incur a
    # separate JSON bufferView. Identical streams share their accessor too.
    motion = bytearray()

    def store(data, kind, *, time=False):
        key = (kind, time, data.tobytes())
        if key not in streams:
            acc = {"bufferView": 0, "byteOffset": len(motion), "componentType": 5126, "type": kind,
                   "count": data.size if kind == "SCALAR" else len(data)}
            if time:
                acc.update(min=[float(data[0])], max=[float(data[-1])])
            streams[key] = len(buffer.accessors)
            buffer.accessors.append(acc)
            motion.extend(key[2])
        return streams[key]

    for clip, spec in zip(doc["animations"], clips, strict=True):
        start, end = spec["frame_start"], spec["frame_end"]
        mandatory = sorted({0, end - start, *(f-start for f in protected_frames if start <= f <= end)})
        paths = {}
        for channel in clip["channels"]:
            prop = channel["target"]["path"]
            if paths.setdefault(channel["sampler"], prop) != prop:
                raise ValueError("Ambiguous shared animation sampler")
        for i, sampler in enumerate(clip["samplers"]):
            prop = paths[i]
            times = buffer.read(sampler["input"]).ravel().astype(float)
            values = buffer.read(sampler["output"]).reshape(len(times), -1)
            method = sampler.get("interpolation", "LINEAR")
            if (method not in {"STEP", "LINEAR"} or len(times) != end - start + 1 or
                    not np.all(np.diff(times) > 0) or not np.isfinite(values).all()):
                raise ValueError("Expected dense finite scene samples")
            keep, error = _indices(prop, times, values, mandatory, limits[prop], method == "STEP")
            before += len(times)
            after += int(keep.sum())
            maxima[prop] = max(maxima[prop], error)
            kind = doc["accessors"][sampler["output"]]["type"]
            sampler.update(input=store(times[keep].astype("<f4"), "SCALAR", time=True),
                           output=store(values[keep], kind))
    original_size = path.stat().st_size
    trial = path.with_suffix(".reduced.glb")
    buffer.put(motion)
    buffer.finish_batch(trial, doc.get("meshes", ()), rebuilt_motion=True)
    reduced_size = trial.stat().st_size
    applied = reduced_size < original_size
    if applied:
        trial.replace(path)
    else:
        trial.unlink()
    return {"applied": applied, "original_bytes": original_size, "candidate_bytes": reduced_size,
            "original_keys": before, "candidate_keys": after, "candidate_max_error": maxima,
            "scope": "Local channels at original key times. Rotation in degrees; translation in meters. "
                     "Recheck motion in the target loader. Larger or equal candidates are discarded."}
