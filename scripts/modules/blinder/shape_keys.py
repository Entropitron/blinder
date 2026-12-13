# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Create and set mesh shape keys.

glTF profiles export shape keys as morph targets (``export_morph``, on by default).
USD profiles export them as UsdSkel blend shapes (``export_shapekeys``, on by default).
Both are enabled explicitly on the export profiles.
"""

from __future__ import annotations

from typing import Any

import blinder

from . import api


def validate_targets(spec):
    """Check references and topology before compilation clears the live scene."""
    if not spec.get("morph_targets"):
        return
    if any(spec.get(k) for k in ("apply_scale", "remesh", "optimize", "geometry_nodes", "modifiers")):
        raise ValueError(f"{spec['name']}: morph targets require an unmodified mesh")
    names = {"Basis"}
    for target in spec["morph_targets"]:
        name = target["name"]
        if name in names or not name.strip() or "\0" in name or len(name.encode()) > 63:
            raise ValueError(f"Invalid, reserved or duplicate morph name: {name!r}")
        names.add(name)
        seen = set()
        for delta in target["deltas"]:
            vertex = delta["vertex"]
            if vertex >= len(spec["verts"]) or vertex in seen:
                raise ValueError(f"{name}: missing or repeated morph vertex {vertex}")
            seen.add(vertex)
        frames = [k["frame"] for k in target.get("keyframes", ())]
        if any(a >= b for a, b in zip(frames, frames[1:])):
            raise ValueError(f"{name}: morph frames must be strictly increasing")
        if not frames and "interpolation" in target:
            raise ValueError(f"{name}: interpolation requires keyframes")


def apply_targets(obj, targets):
    from mathutils import Vector
    from . import animation

    obj.shape_key_add(name="Basis", from_mix=False)
    for target in targets:
        block = obj.shape_key_add(name=target["name"], from_mix=False)
        for delta in target["deltas"]:
            block.data[delta["vertex"]].co += Vector(delta["offset"])
        if "keyframes" not in target:
            block.value = target.get("value", 0)
            continue
        frames = set()
        for key in target["keyframes"]:
            block.value = key["value"]
            block.keyframe_insert("value", frame=key["frame"])
            frames.add(key["frame"])
        animation._apply_interpolation(obj.data.shape_keys, frames, {block.path_from_id("value")},
                                       target.get("interpolation", "LINEAR").upper())


def extract_targets(mesh):
    """Recover live relative shapes, including edits made after compilation."""
    import numpy as np
    from . import animation

    keys = mesh.shape_keys
    anim = keys.animation_data
    if not keys.use_relative or (anim and (anim.drivers or anim.nla_tracks)):
        raise ValueError("Scene IR requires relative morph targets with direct weight tracks")
    curves = animation._action_fcurves(keys)
    by_path = {curve.data_path: curve for curve in curves}
    if len(by_path) != len(curves):
        raise ValueError("Layered morph tracks must be baked before saving")
    basis = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    keys.reference_key.data.foreach_get("co", basis.ravel())
    coords = np.empty_like(basis)
    targets = []
    for block in keys.key_blocks[1:]:
        if block.relative_key != keys.reference_key or block.vertex_group or block.mute:
            raise ValueError(f"{block.name}: bake masked, muted or chained morphs before saving")
        block.data.foreach_get("co", coords.ravel())
        changed = np.flatnonzero(np.any(coords != basis, axis=1))
        target = {"name": block.name, "deltas": [
            {"vertex": int(i), "offset": (coords[i] - basis[i]).tolist()} for i in changed
        ]}
        curve = by_path.pop(block.path_from_id("value"), None)
        if curve is None:
            target["value"] = block.value
        else:
            points = curve.keyframe_points
            modes = {point.interpolation for point in points}
            if (curve.modifiers or curve.mute or curve.extrapolation != "CONSTANT"
                    or len(modes) != 1 or not modes <= {"LINEAR", "CONSTANT"}
                    or any(not point.co.x.is_integer() for point in points)):
                raise ValueError(f"{block.name}: bake morph motion to linear or constant whole-frame keys")
            target["interpolation"] = modes.pop()
            target["keyframes"] = [{"frame": int(p.co.x), "value": p.co.y} for p in points]
        targets.append(target)
    if by_path:
        raise ValueError("Unsupported animation on morph data")
    return targets


def _keys(mesh: blinder.types.Mesh) -> list[dict[str, Any]]:
    block = mesh.shape_keys
    if block is None:
        return []
    return [{"name": key.name, "value": round(float(key.value), 6)} for key in block.key_blocks]


def _write_positions(key: blinder.types.ShapeKey, positions: list[Any]) -> None:
    if len(positions) != len(key.data):
        raise ValueError(f"positions has {len(positions)} items, mesh has {len(key.data)} vertices")
    for item, co in zip(key.data, positions):
        if not isinstance(co, (list, tuple)) or len(co) != 3:
            raise ValueError(f"each position must be a 3-vector, got {co!r}")
        item.co = (float(co[0]), float(co[1]), float(co[2]))


def edit_shape_key(
    target: str,
    action: str,
    *,
    name: str,
    value: float | None = None,
    positions: list[Any] | None = None,
) -> dict[str, Any]:
    """``add`` creates a key (and Basis if needed). ``set`` updates value and positions."""
    if action not in ("add", "set"):
        raise ValueError("action must be 'add' or 'set'")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("name must be a non-empty string")
    obj = api.get_object(target)
    mesh = api._require_mesh(obj)
    if action == "add":
        if mesh.shape_keys is not None and name in mesh.shape_keys.key_blocks:
            raise ValueError(f"shape key {name!r} already exists on {obj.name!r}")
        if mesh.shape_keys is None:
            obj.shape_key_add(name="Basis", from_mix=False)
        key = obj.shape_key_add(name=name, from_mix=False)
    else:
        if mesh.shape_keys is None or name not in mesh.shape_keys.key_blocks:
            raise ValueError(f"shape key {name!r} is not on {obj.name!r}")
        key = mesh.shape_keys.key_blocks[name]
    if positions is not None:
        _write_positions(key, positions)
    if value is not None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"value must be a number, got {value!r}")
        key.value = float(value)
    return {"name": obj.name, "action": action, "shape_key": name, "keys": _keys(mesh)}
