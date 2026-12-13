# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Append and evaluate glTF tracks in their native coordinate and time system."""

import math
import re
from contextlib import nullcontext

import numpy as np

from .gltf_data import FloatStreams, item, open_asset


_NODE = re.compile(r"/nodes/(0|[1-9][0-9]*)/(translation|rotation|scale|weights)")
_MATERIAL = re.compile(r"/materials/(0|[1-9][0-9]*)/(emissiveFactor|pbrMetallicRoughness/"
                       r"(?:baseColorFactor|metallicFactor|roughnessFactor))")
_CAMERA = re.compile(r"/cameras/(0|[1-9][0-9]*)/perspective/yfov")
_LIGHT = re.compile(r"/extensions/KHR_lights_punctual/lights/(0|[1-9][0-9]*)/(color|intensity)")
_WIDTH = {"translation": 3, "rotation": 4, "scale": 3, "emissiveFactor": 3, "baseColorFactor": 4,
          "metallicFactor": 1, "roughnessFactor": 1, "yfov": 1, "color": 3, "intensity": 1}
_MATERIAL_KEYS = {"emissiveFactor", "baseColorFactor", "metallicFactor", "roughnessFactor"}
_METHODS = ("STEP", "LINEAR", "CUBICSPLINE")


def target_path(target):
    pointer = target.get("extensions", {}).get("KHR_animation_pointer")
    if pointer:
        return pointer["pointer"]
    if "node" in target:
        return f"/nodes/{target['node']}/{target['path']}"
    return None


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _pointer(path):
    return {"path": "pointer", "extensions": {"KHR_animation_pointer": {"pointer": path}}}


def _punctual_light(doc, index):
    lights = doc.get("extensions", {}).get("KHR_lights_punctual", {}).get("lights")
    if not isinstance(lights, list) or index >= len(lights) or not isinstance(lights[index], dict):
        raise ValueError(f"Missing KHR_lights_punctual lights[{index}]")
    return lights[index]


def _target(doc, path):
    node = _NODE.fullmatch(path)
    if node:
        index, kind = int(node[1]), node[2]
        obj = item(doc, "nodes", index)
        if "matrix" in obj:
            raise ValueError(f"Matrix node cannot be animated: {path}")
        if kind == "weights":
            mesh = item(doc, "meshes", obj.get("mesh"))
            widths = {len(p.get("targets", [])) for p in mesh["primitives"]}
            if len(widths) != 1 or 0 in widths:
                raise ValueError("Expected consistent morph targets on every primitive")
            width, = widths
        else:
            width = _WIDTH[kind]
        return {"node": index, "path": kind}, kind, width
    material = _MATERIAL.fullmatch(path)
    if material:
        value = item(doc, "materials", int(material[1]))
        for field in material[2].split("/"):
            if field not in value:
                raise ValueError(f"Author the material property before animating it: {path}")
            value = value[field]
        kind = path.rsplit("/", 1)[1]
        return _pointer(path), kind, _WIDTH[kind]
    camera = _CAMERA.fullmatch(path)
    if camera:
        spec = item(doc, "cameras", int(camera[1]))
        perspective = spec.get("perspective") if spec.get("type") == "perspective" else None
        if not isinstance(perspective, dict) or "yfov" not in perspective:
            raise ValueError(f"Author the property before animating it: {path}")
        if not _number(perspective["yfov"]):
            raise ValueError(f"Incorrect perspective yfov shape: {path}")
        return _pointer(path), "yfov", _WIDTH["yfov"]
    light = _LIGHT.fullmatch(path)
    if light:
        field = light[2]
        spec = _punctual_light(doc, int(light[1]))
        if field not in spec:
            raise ValueError(f"Author the property before animating it: {path}")
        value = spec[field]
        if field == "color" and not (
                isinstance(value, list) and len(value) == 3 and all(_number(v) for v in value)):
            raise ValueError(f"Incorrect light color shape: {path}")
        if field == "intensity" and not _number(value):
            raise ValueError(f"Incorrect light intensity shape: {path}")
        return _pointer(path), field, _WIDTH[field]
    raise ValueError(f"Unsupported animation property: {path}")


def _pointer_ranges(kind, keys, path):
    if kind in _MATERIAL_KEYS and np.any((keys < 0) | (keys > 1)):
        raise ValueError("Material keys must be in [0,1]")
    if kind == "color" and np.any((keys < 0) | (keys > 1)):
        raise ValueError(f"Light color keys must be in [0,1]: {path}")
    if kind == "intensity" and np.any(keys < 0):
        raise ValueError(f"Light intensity keys must be nonnegative: {path}")
    if kind == "yfov" and np.any((keys <= 0) | (keys >= math.pi)):
        raise ValueError(f"Perspective yfov keys must be inside (0, pi): {path}")


def _cubic_extrema(times, values):
    """Interior component extrema of the stored float32 Hermite segments."""
    # Tangents are derivatives per second. Rescale *after* widening; even a
    # finite float32 slope and interval can overflow when multiplied.
    span = np.diff(times.astype(float))[:, None]
    p = values[1::3].astype(float)
    outgoing = span * values[2:-1:3]
    incoming = span * values[3::3]
    # Work from each end to avoid subtracting almost equal values when
    # evaluating a turning point very close to the final key.
    for start, end, m, n in ((p[:-1], p[1:], outgoing, incoming), (p[1:], p[:-1], -incoming, -outgoing)):
        delta = end - start
        a, b = m + n - 2 * delta, 3 * delta - 2 * m - n
        # 3 a u² + 2 b u + m = 0. The second root also handles linear
        # derivatives. No sign change is possible at a double root.
        disc = b * b - 3 * a * m
        q = -b - np.copysign(np.sqrt(np.maximum(disc, 0)), b)
        for top, bottom in ((q, 3 * a), (m, q)):
            u = np.divide(top, bottom, where=bottom != 0, out=np.zeros_like(q))
            mask = (disc > 0) & (u > 0) & (u <= .5)
            if mask.any():
                t = u[mask]
                yield start[mask] + t * (m[mask] + t * (b[mask] + t * a[mask]))


def cubic_bounds(samples, times):
    """Range of a scalar glTF track, including interior turns, for scene import."""
    values = np.asarray(samples, dtype=float).reshape(-1, 1)
    keys = values[1::3]
    low, high = keys.min(), keys.max()
    for extrema in _cubic_extrema(np.asarray(times, dtype=float), values):
        low = min(low, extrema.min())
        high = max(high, extrema.max())
    return float(low), float(high)


def _check_times(times, method):
    if method not in _METHODS or len(times) < (2 if method == "CUBICSPLINE" else 1):
        raise ValueError("Invalid interpolation or too few animation keys")
    if not np.isfinite(times).all() or times[0] < 0 or not np.all(np.diff(times) > 0):
        raise ValueError("Animation times must be nonnegative and strictly increasing at float32 precision")


def _cubic_holds(times, values, end):
    """Make clamping explicit for players that extend tracks by copying entire keys.

    Copying an endpoint with its tangents creates an unintended Hermite arc.
    Only change the unused outer tangent on each extended side. The original
    segments (including their one-sided derivatives) stay intact.
    """
    before, after = int(times[0] > 0), int(times[-1] < end)
    if not (before or after):
        return times, values
    stamps = np.pad(times, (before, after), constant_values=(0, end))
    keys = np.zeros((len(stamps), 3, values.shape[1]), dtype=values.dtype)
    keys[before:before + len(times)] = values.reshape(len(times), 3, -1)
    if before:
        keys[0, 1] = keys[1, 1]
        keys[1, 0] = 0
    if after:
        keys[-1, 1] = keys[-2, 1]
        keys[-2, 2] = 0
    return stamps, keys.reshape(-1, values.shape[1])


def append_clip(doc, clip):
    """One embedded buffer for the clip; never rebuild a shared source buffer or reorder indices."""
    animations = doc.setdefault("animations", [])
    if any(a.get("name") == clip["name"] for a in animations):
        raise ValueError("Clip name already exists")
    streams = FloatStreams(doc)
    animation = {"name": clip["name"], "channels": [], "samplers": []}
    inputs = {}
    seen = set()
    end = np.float32(max((c["times"][-1] for c in clip["channels"] if c["times"]), default=0))

    for channel in clip["channels"]:
        path = channel["path"]
        if path in seen:
            raise ValueError(f"Duplicate animation channel: {path}")
        seen.add(path)
        target, kind, width = _target(doc, path)
        method = channel.get("interpolation", "LINEAR")
        times = np.asarray(channel["times"], dtype="<f4")
        _check_times(times, method)
        values = np.asarray(channel["values"], dtype="<f4")
        cubic = method == "CUBICSPLINE"
        if values.shape != (len(times) * (3 if cubic else 1), width) or not np.isfinite(values).all():
            raise ValueError(f"Invalid key shape or non-finite values for {path}")
        keys = values[1::3] if cubic else values
        if kind == "rotation" and np.any(np.abs(np.linalg.norm(keys, axis=1) - 1) > 1e-6):
            raise ValueError("Rotation keys must be unit quaternions in XYZW order")
        if target["path"] == "pointer":
            _pointer_ranges(kind, keys, path)
            if cubic:
                for extrema in _cubic_extrema(times, values):
                    try:
                        _pointer_ranges(kind, extrema, path)
                    except ValueError as exc:
                        raise ValueError(f"Cubic overshoot between keys at {path}: {exc}") from exc
            used = doc.setdefault("extensionsUsed", [])
            if "KHR_animation_pointer" not in used:
                used.append("KHR_animation_pointer")
        if cubic:
            times, values = _cubic_holds(times, values, end)
        key = times.tobytes()
        if key not in inputs:
            inputs[key] = streams.add(times[:, None], time=True)
        output = streams.add(values.reshape(-1, 1) if kind == "weights" else values)
        animation["channels"].append({"sampler": len(animation["samplers"]), "target": target})
        animation["samplers"].append({"input": inputs[key], "output": output, "interpolation": method})
    if not seen:
        raise ValueError("Expected at least one animation channel")
    streams.finish()
    animations.append(animation)
    return len(animations) - 1


def _interpolate(times, data, t, method, rotation):
    i = int(times.searchsorted(t, side="right")) - 1
    if i < 0 or i == len(times) - 1 or method == "STEP":
        result = data[max(0, i), 1 if method == "CUBICSPLINE" else 0]
    else:
        span = times[i + 1] - times[i]
        u = (t - times[i]) / span
        if method == "CUBICSPLINE":
            a, outgoing = data[i, 1:]
            incoming, b = data[i + 1, :2]
            result = ((1 - u)**2 * ((1 + 2*u)*a + span*u*outgoing)
                      + u*u * ((3 - 2*u)*b - span*(1 - u)*incoming))
        else:
            a, b = data[i, 0], data[i + 1, 0]
            if rotation:
                # Quantized keys need normalization before the dot product,
                # not just after interpolation. Never normalize cubic tangents.
                lengths = np.linalg.norm([a, b], axis=1)
                if np.any(lengths < 1e-10):
                    raise ValueError("Rotation key has zero length")
                a, b = a / lengths[0], b / lengths[1]
                dot = a @ b
                if dot < 0:
                    b, dot = -b, -dot
                if dot < .999999:
                    angle = math.acos(dot)
                    result = a * math.sin((1 - u)*angle) + b * math.sin(u*angle)
                else:
                    result = (1 - u)*a + u*b
            else:
                result = (1 - u)*a + u*b
    if rotation:
        length = np.linalg.norm(result)
        if length < 1e-10:
            raise ValueError("Rotation interpolated to zero length")
        result = result / length
    return result


def sample(filepath, animation, seconds, *, paths=None, asset=None):
    """Sample local channel values, not world transforms or skinning. Clamp outside each track."""
    with open_asset(filepath) if asset is None else nullcontext(asset) as asset:
        clip = item(asset.doc, "animations", animation)
        channels = {}
        inputs = {}
        remaining = 65536
        time_budget = 4_000_000
        if not all(math.isfinite(t) for t in seconds):
            raise ValueError("Expected finite sample times")
        for channel in clip["channels"]:
            path = target_path(channel["target"])
            if paths is not None and path not in paths:
                continue
            if not path or path in channels:
                raise ValueError(f"Missing or duplicate target: {path}")
            _, kind, width = _target(asset.doc, path)
            remaining -= len(seconds) * width
            if remaining < 0:
                raise ValueError("Select fewer paths or sample times (65536 output components per call)")
            sampler = item(clip, "samplers", channel["sampler"])
            method = sampler.get("interpolation", "LINEAR")
            key = sampler["input"]
            if key not in inputs:
                stream = asset.accessor(key)
                if stream.kind != "SCALAR" or stream.component != 5126:
                    raise ValueError("Expected float animation times")
                time_budget -= stream.count
                if time_budget < 0:
                    raise ValueError("More than four million time keys; select fewer paths")
                inputs[key] = stream.read(0, stream.count).ravel().astype(float)
            times = inputs[key]
            _check_times(times, method)
            output = asset.accessor(sampler["output"])
            n = 3 if method == "CUBICSPLINE" else 1
            shape = "SCALAR" if kind == "weights" or width == 1 else f"VEC{width}"
            if output.kind != shape or output.count * output.width != times.size * n * width:
                raise ValueError(f"Incorrect animation stream shape for {path}")
            samples = []
            for t in seconds:
                # Only the two bracketing keys, including their tangents, need to be resident.
                a = max(0, int(times.searchsorted(t, side="right")) - 1)
                b = min(a + 2, len(times))
                rows = n * width // output.width
                data = output.read(a * rows, (b - a) * rows).astype(float).reshape(b - a, n, width)
                samples.append(_interpolate(times[a:b], data, t, method, kind == "rotation").tolist())
            channels[path] = samples
        if paths is not None and set(paths) - channels.keys():
            raise ValueError(f"Missing clip channels: {sorted(set(paths) - channels.keys())}")
        return {"animation": animation, "name": clip.get("name"), "seconds": seconds, "channels": channels}
