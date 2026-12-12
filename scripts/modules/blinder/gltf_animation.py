# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Append and evaluate glTF tracks in their native coordinate and time system."""

import base64
import math
import re

import numpy as np

from .gltf_data import item, open_asset


_NODE = re.compile(r"/nodes/(0|[1-9][0-9]*)/(translation|rotation|scale|weights)")
_MATERIAL = re.compile(r"/materials/(0|[1-9][0-9]*)/(emissiveFactor|pbrMetallicRoughness/"
                       r"(?:baseColorFactor|metallicFactor|roughnessFactor))")
_WIDTH = {"translation": 3, "rotation": 4, "scale": 3, "emissiveFactor": 3, "baseColorFactor": 4,
          "metallicFactor": 1, "roughnessFactor": 1}
_METHODS = ("STEP", "LINEAR", "CUBICSPLINE")


def target_path(target):
    pointer = target.get("extensions", {}).get("KHR_animation_pointer")
    if pointer:
        return pointer["pointer"]
    if "node" in target:
        return f"/nodes/{target['node']}/{target['path']}"
    return None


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
    if not material:
        raise ValueError(f"Unsupported animation property: {path}")
    value = item(doc, "materials", int(material[1]))
    for field in material[2].split("/"):
        if field not in value:
            raise ValueError(f"Author the material property before animating it: {path}")
        value = value[field]
    kind = path.rsplit("/", 1)[1]
    return {"path": "pointer", "extensions": {"KHR_animation_pointer": {"pointer": path}}}, kind, _WIDTH[kind]


def _check_times(times, method):
    if method not in _METHODS or len(times) < (2 if method == "CUBICSPLINE" else 1):
        raise ValueError("Invalid interpolation or too few animation keys")
    if not np.isfinite(times).all() or times[0] < 0 or not np.all(np.diff(times) > 0):
        raise ValueError("Animation times must be nonnegative and strictly increasing at float32 precision")


def append_clip(doc, clip):
    """One embedded buffer for the clip; never rebuild a shared source buffer or reorder indices."""
    animations = doc.setdefault("animations", [])
    if any(a.get("name") == clip["name"] for a in animations):
        raise ValueError("Clip name already exists")
    buffers = doc.setdefault("buffers", [])
    views = doc.setdefault("bufferViews", [])
    streams = doc.setdefault("accessors", [])
    animation = {"name": clip["name"], "channels": [], "samplers": []}
    blob = bytearray()
    inputs = {}
    seen = set()

    def store(data, *, time=False):
        count, width = data.shape
        spec = {"type": "SCALAR" if width == 1 else f"VEC{width}", "componentType": 5126,
                "count": count, "bufferView": len(views)}
        if time:
            spec.update(min=data[0].tolist(), max=data[-1].tolist())
        views.append({"buffer": len(buffers), "byteOffset": len(blob), "byteLength": data.nbytes})
        blob.extend(data.tobytes())
        streams.append(spec)
        return len(streams) - 1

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
            if np.any((keys < 0) | (keys > 1)):
                raise ValueError("Material keys must be in [0,1]")
            used = doc.setdefault("extensionsUsed", [])
            if "KHR_animation_pointer" not in used:
                used.append("KHR_animation_pointer")
        key = times.tobytes()
        if key not in inputs:
            inputs[key] = store(times[:, None], time=True)
        output = store(values.reshape(-1, 1) if kind == "weights" else values)
        animation["channels"].append({"sampler": len(animation["samplers"]), "target": target})
        animation["samplers"].append({"input": inputs[key], "output": output, "interpolation": method})
    if not seen:
        raise ValueError("Expected at least one animation channel")
    buffers.append({"byteLength": len(blob), "uri": "data:application/octet-stream;base64," +
                    base64.b64encode(blob).decode()})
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


def sample(filepath, animation, seconds, *, paths=None):
    """Sample local channel values, not world transforms or skinning. Clamp outside each track."""
    with open_asset(filepath) as asset:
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
