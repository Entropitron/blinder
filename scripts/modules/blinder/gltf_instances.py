# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""EXT_mesh_gpu_instancing bindings and bounded-memory prototype bounds."""

import math

import numpy as np

from .gltf_data import FloatStreams, item

EXTENSION = "EXT_mesh_gpu_instancing"


def append_instances(document, index, copies):
    node = item(document, "nodes", index)
    mesh = item(document, "meshes", node.get("mesh"))
    if "skin" in node or any("targets" in p or p.get("mode", 4) != 4 for p in mesh["primitives"]):
        raise ValueError("GPU instances require a static triangle mesh")
    extensions = node.setdefault("extensions", {})
    extras = node.setdefault("extras", {})
    if EXTENSION in extensions or not isinstance(extras, dict) or "blinder_instances" in extras:
        raise ValueError("Cannot replace existing instance bindings or non-object extras")
    ids = [copy["id"] for copy in copies]
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("Expected unique instance IDs within the node")
    streams = FloatStreams(document)
    attributes = {"TRANSLATION": streams.add([copy["translation"] for copy in copies])}
    if any("rotation" in copy for copy in copies):
        rotations = [copy.get("rotation", [0, 0, 0, 1]) for copy in copies]
        if any(abs(math.hypot(*q) - 1) > 1e-6 for q in rotations):
            raise ValueError("Instance rotations must be unit XYZW quaternions")
        attributes["ROTATION"] = streams.add(rotations)
    if any("scale" in copy for copy in copies):
        scales = [copy.get("scale", [1, 1, 1]) for copy in copies]
        if any(min(s) <= 0 for s in scales):
            raise ValueError("Use positive scales for instanced triangle winding")
        attributes["SCALE"] = streams.add(scales)
    streams.finish()
    extensions[EXTENSION] = {"attributes": attributes}
    extras["blinder_instances"] = {"version": 1, "ids": ids}
    for key in ("extensionsUsed", "extensionsRequired"):
        if EXTENSION not in document.setdefault(key, []):
            document[key].append(EXTENSION)


def _channels(asset, attributes):
    channels = {key: asset.accessor(i) for key, i in attributes.items()}
    counts = {stream.count for stream in channels.values()}
    if len(counts) != 1:
        raise ValueError("Missing or inconsistent instance counts")
    count, = counts
    for key, stream in channels.items():
        if key.startswith("_"):
            continue
        if key == "ROTATION":
            if stream.kind == "VEC4" and (stream.component == 5126 or
                                         (stream.normalized and stream.component in (5120, 5122))):
                continue
        elif key in ("TRANSLATION", "SCALE") and stream.kind == "VEC3" and stream.component == 5126:
            continue
        raise ValueError(f"Invalid instance attribute: {key}")
    return channels, count


def transforms(count, translation=None, rotation=None, scale=None):
    """Compose a batch of glTF T R S matrices, one per instance or pose."""
    result = np.tile(np.eye(4), (count, 1, 1))
    linear = result[:, :3, :3]
    if rotation is not None:
        q = np.asarray(rotation, dtype=float)
        lengths = np.linalg.norm(q, axis=-1, keepdims=True)
        if np.any(np.abs(lengths - 1) > .01):
            raise ValueError("Invalid glTF quaternion")
        x, y, z, w = (q / lengths).T
        linear[:, 0, :] = np.stack([1-2*(y*y+z*z), 2*(x*y-w*z), 2*(x*z+w*y)], axis=-1)
        linear[:, 1, :] = np.stack([2*(x*y+w*z), 1-2*(x*x+z*z), 2*(y*z-w*x)], axis=-1)
        linear[:, 2, :] = np.stack([2*(x*z-w*y), 2*(y*z+w*x), 1-2*(x*x+y*y)], axis=-1)
    if scale is not None:
        linear *= np.asarray(scale)[..., None, :]
    if translation is not None:
        result[:, :3, 3] = translation
    return result


def _matrices(channels, start, count):
    return transforms(count, **{name.lower(): stream.read(start, count) for name, stream in channels.items()
                                if not name.startswith("_")})


def instance_matrix(asset, attributes, index):
    channels, count = _channels(asset, attributes)
    if not 0 <= index < count:
        raise ValueError("Instance index outside attribute range")
    return _matrices(channels, index, 1)[0]


def bounds(asset, attributes, matrix, positions):
    """Measure the mesh once and transform its local box for each copy, never each vertex per copy."""
    channels, count = _channels(asset, attributes)
    low, high = np.full(3, np.inf), np.full(3, -np.inf)
    for points in positions.chunks():
        low = np.minimum(low, points.min(axis=0))
        high = np.maximum(high, points.max(axis=0))
    center, half = (low + high) / 2, (high - low) / 2
    for start in range(0, count, 4096):
        n = min(count - start, 4096)
        world = matrix @ _matrices(channels, start, n)
        linear = world[:, :3, :3]
        midpoint = linear @ center + world[:, :3, 3]
        radius = np.abs(linear) @ half
        yield np.minimum.reduce(midpoint - radius, axis=0), np.maximum.reduce(midpoint + radius, axis=0)
