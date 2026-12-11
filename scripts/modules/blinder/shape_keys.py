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
