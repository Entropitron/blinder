# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Named sculpt layers stored on the mesh.

Each layer is a float32 point attribute ``.sculpt_layer_<name>``: the
displacement from the base, not the final position. The base is the float32
point attribute ``.sculpt_base``. Order, strength, and enabled live in one
JSON custom property, ``blinder_sculpt_layers``. Both attributes use a dot
prefix, so USD skips them and glTF does not export them unless
``export_attributes`` is turned on.

Live coordinates are the evaluated stack, in layer order:

    co = base + sum(strength * displacement)   for each enabled layer

Strength 0, or every layer disabled, writes the stored base bytes back, so
the float32 coordinates match the base. One enabled layer is a lerp from the
base to the strength-1 positions. Strength 0.5 is the midpoint of those two
float32 arrays. Strength 1 is the fully applied layer.

``blinder_sculpt`` with ``layer`` set stores that call's net displacement
(the positions it would write, minus the positions the op started from) as
the named layer and then leaves ``co`` at the evaluated stack. The op starts
from the current evaluated mesh. When the name already exists, the op starts
from the stack with that layer removed and the net displacement replaces the
stored one. The stored base is left unchanged.

``blinder_sculpt`` without ``layer`` writes positions the way it does today
and creates no layer attribute. If layers already exist, that same write is
added to the stored base so the other displacements stay on top.

``dry_run`` does not create or change a layer and does not write positions.

``to_shape_key`` is optional. It copies one named layer into a relative shape
key of the same name and leaves the layer stored. The Basis key is the stored
sculpt base, not the evaluated stack, and the new key is that base plus the
layer displacement, so the morph delta matches the displacement. The shape key
value is the layer strength. Live ``co`` stays the evaluated stack.

``from_shape_key`` reads one relative shape key whose relative key is Basis.
Displacement is the key coordinates minus Basis, strength is the key value,
and the layer is enabled. A new name is appended. An existing name replaces
that layer's displacement and strength. The stack is evaluated afterwards.
A mesh with no layers takes the Basis coordinates as its sculpt base.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np

from .regions import InputError

PREFIX = ".sculpt_layer_"
BASE_ATTR = ".sculpt_base"
PROP = "blinder_sculpt_layers"
ATTR_MAX = 63
ACTIONS = (
    "list",
    "set",
    "reorder",
    "rename",
    "delete",
    "merge",
    "bake",
    "to_shape_key",
    "from_shape_key",
)
_ACTION_KEYS = {
    "list": ("object", "action"),
    "set": ("object", "action", "layer", "strength", "enabled"),
    "reorder": ("object", "action", "order"),
    "rename": ("object", "action", "layer", "name"),
    "delete": ("object", "action", "layer", "layers"),
    "merge": ("object", "action", "layers", "name"),
    "bake": ("object", "action", "layers"),
    "to_shape_key": ("object", "action", "layer"),
    "from_shape_key": ("object", "action", "layer"),
}
_DOCUMENT_KEYS = ("base", "layers")
_LAYER_KEYS = ("name", "strength", "enabled", "displacement")

DESCRIPTION = (
    "List and edit sculpt layers stored on one mesh. "
    "Each layer is the float vector attribute .sculpt_layer_<name>, the displacement from the base. "
    "The base is the float vector attribute .sculpt_base. "
    "Order, strength, and enabled are JSON on the mesh custom property blinder_sculpt_layers. "
    "Live coordinates are the evaluated stack: base plus each enabled layer's strength times its displacement, in order. "
    "Strength 0.5 is the exact midpoint between the stored base and the fully applied layer. "
    "Strength is a finite number from 0 to 1. Enabled is a boolean. "
    "Disabling a layer restores the base for that contribution. "
    "Actions: list, set, reorder, rename, delete, merge, bake, to_shape_key, and from_shape_key. "
    "set changes strength and/or enabled on one layer. "
    "reorder takes the full ordered name list. "
    "rename, delete, and merge name the layers they touch. "
    "merge combines the named layers into one layer by summing strength-weighted displacements, then removes the sources. "
    "bake writes the evaluated positions into the base, removes the baked layers, and leaves coordinates equal to the pre-bake mesh. "
    "to_shape_key copies one named layer into a relative shape key of the same name. "
    "The Basis key is the stored sculpt base, and the new key is that base plus the layer displacement, so the delta matches the displacement. "
    "The shape key value is the layer strength. The layer stays stored and live coordinates stay unchanged. "
    "from_shape_key reads one relative shape key whose relative key is Basis and stores it as a sculpt layer of the same name. "
    "Displacement is the key minus Basis, strength is the key value, and the layer is enabled. "
    "A new name is appended. An existing name replaces that layer's displacement and strength, then the stack is evaluated. "
    "Every action returns the layer list. "
    "An unknown action or unknown key is INVALID_PARAM and leaves the mesh unchanged. "
    "A missing layer, a duplicate shape key, a missing shape key, a muted key, a vertex group, or a key that is not relative to Basis is INVALID_PARAM and leaves the mesh unchanged. "
    "Default export bakes the evaluated positions into the mesh and does not write .sculpt_* attributes or blinder_sculpt_layers. "
    "Shape keys are optional. Without to_shape_key, export writes no morph target and no blend shape."
)


@dataclass
class Layer:
    name: str
    strength: float
    enabled: bool
    displacement: np.ndarray


@dataclass
class Stack:
    base: np.ndarray
    order: list[str] = field(default_factory=list)
    layers: dict[str, Layer] = field(default_factory=dict)


def attribute_name(name: str) -> str:
    return f"{PREFIX}{name}"


def _fail(message: str, path: str, details: dict | None = None) -> None:
    raise InputError("INVALID_PARAM", message, path, details or {})


def validate_layer_name(name: str, path: str) -> str:
    """Reject an empty name or one that does not fit in a 63-byte attribute name."""
    if not isinstance(name, str) or name == "":
        _fail("layer name must be a non-empty string.", path, {})
    if "\x00" in name:
        _fail("layer name must not contain a NUL byte.", path, {})
    attr = attribute_name(name)
    size = len(attr.encode("utf-8"))
    if size > ATTR_MAX:
        _fail(
            f"layer name {name!r} does not fit in a 63-byte attribute name. {attr!r} is {size} UTF-8 bytes.",
            path,
            {"attribute": attr, "bytes": size, "max_bytes": ATTR_MAX},
        )
    return name


def parse_call_layer(layer):
    """Return the layer name for ``blinder_sculpt``, or None when the argument is omitted."""
    if layer is None:
        return None
    if isinstance(layer, dict):
        unknown = sorted(str(key) for key in layer)
        if unknown:
            _fail(
                f"Unknown key {unknown[0]!r}. layer is a string name. Valid keys: [].",
                f"layer.{unknown[0]}",
                {"valid_keys": [], "unknown": unknown},
            )
        _fail("layer must be a non-empty string. Valid keys: [].", "layer", {"valid_keys": []})
    if not isinstance(layer, str):
        _fail("layer must be a non-empty string.", "layer", {})
    return validate_layer_name(layer, "layer")


def evaluate_positions(base: np.ndarray, layers: list[tuple[np.ndarray, float, bool]]) -> np.ndarray:
    """Evaluate the stack to float32 coordinates.

    ``layers`` is ``(displacement, strength, enabled)`` in order. No active
    layer returns a copy of ``base``. One active layer lerps the base toward
    the strength-1 positions, so 0.5 is their midpoint.
    """
    active = [
        (displacement, float(strength))
        for displacement, strength, enabled in layers
        if enabled and float(strength) != 0.0
    ]
    if not active:
        return np.array(base, dtype=np.float32, copy=True)
    if len(active) == 1:
        displacement, strength = active[0]
        full = (base.astype(np.float64) + displacement.astype(np.float64)).astype(np.float32)
        if strength == 1.0:
            return full
        mixed = (1.0 - strength) * base.astype(np.float64) + strength * full.astype(np.float64)
        return mixed.astype(np.float32)
    acc = base.astype(np.float64)
    for displacement, strength in active:
        acc = acc + strength * displacement.astype(np.float64)
    return acc.astype(np.float32)


def _sequence(stack: Stack) -> list[tuple[np.ndarray, float, bool]]:
    return [
        (stack.layers[name].displacement, stack.layers[name].strength, stack.layers[name].enabled)
        for name in stack.order
    ]


def positions_without(stack: Stack, name: str) -> np.ndarray:
    """Evaluated positions with one layer removed. Does not change ``stack``."""
    sequence = []
    for layer_name in stack.order:
        layer = stack.layers[layer_name]
        enabled = False if layer_name == name else layer.enabled
        sequence.append((layer.displacement, layer.strength, enabled))
    return evaluate_positions(stack.base, sequence)


def _layer_rows(stack: Stack | None) -> list[dict]:
    if stack is None:
        return []
    return [
        {
            "name": name,
            "strength": float(stack.layers[name].strength),
            "enabled": bool(stack.layers[name].enabled),
            "attribute": attribute_name(name),
        }
        for name in stack.order
    ]


def _response(obj, stack: Stack | None) -> dict:
    return {"ok": True, "object": obj.name, "layers": _layer_rows(stack)}


def has_layers(obj) -> bool:
    data = getattr(obj, "data", None)
    if data is None or not hasattr(data, "keys"):
        return False
    return PROP in data.keys()


def _owns(name: str) -> bool:
    return name == BASE_ATTR or name.startswith(PREFIX)


def _read_co(mesh) -> np.ndarray:
    count = len(mesh.vertices)
    coords = np.empty((count, 3), dtype=np.float32)
    if count:
        mesh.vertices.foreach_get("co", coords.ravel())
    return coords


def _write_co(mesh, positions: np.ndarray) -> None:
    mesh.vertices.foreach_set("co", np.ascontiguousarray(positions, dtype=np.float32).ravel())
    mesh.update()


def _read_vectors(mesh, name: str, count: int) -> np.ndarray:
    attr = mesh.attributes.get(name)
    if attr is None:
        _fail(f"Missing sculpt attribute {name!r}.", name, {"attribute": name})
    data = np.empty((count, 3), dtype=np.float32)
    if count:
        attr.data.foreach_get("vector", data.ravel())
    return data


def _write_vectors(mesh, name: str, values: np.ndarray) -> None:
    attr = mesh.attributes.get(name)
    if attr is not None and (attr.data_type != "FLOAT_VECTOR" or attr.domain != "POINT" or len(attr.data) != len(values)):
        mesh.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = mesh.attributes.new(name=name, type="FLOAT_VECTOR", domain="POINT")
    if len(values):
        attr.data.foreach_set("vector", np.ascontiguousarray(values, dtype=np.float32).ravel())


def _dump_meta(stack: Stack) -> str:
    payload = {
        "order": list(stack.order),
        "layers": {
            name: {"strength": float(stack.layers[name].strength), "enabled": bool(stack.layers[name].enabled)}
            for name in stack.order
        },
    }
    return json.dumps(payload, separators=(",", ":"))


def _read_mesh(mesh) -> Stack | None:
    if PROP not in mesh.keys():
        return None
    raw = mesh[PROP]
    if not isinstance(raw, str) or not raw:
        _fail("blinder_sculpt_layers must be a JSON string.", PROP, {})
    try:
        meta = json.loads(raw)
    except ValueError as exc:
        _fail("blinder_sculpt_layers must be a JSON object.", PROP, {"error": str(exc)})
    if not isinstance(meta, dict):
        _fail("blinder_sculpt_layers must be a JSON object.", PROP, {})
    unknown = sorted(set(meta) - {"order", "layers"})
    if unknown:
        _fail(
            f"Unknown key {unknown[0]!r}. Valid keys: ['layers', 'order'].",
            PROP,
            {"valid_keys": ["layers", "order"], "unknown": unknown},
        )
    order = meta.get("order")
    stored = meta.get("layers")
    if not isinstance(order, list) or not all(isinstance(item, str) for item in order):
        _fail("blinder_sculpt_layers order must be a list of layer names.", PROP, {})
    if not isinstance(stored, dict):
        _fail("blinder_sculpt_layers layers must be an object.", PROP, {})
    if set(order) != set(stored) or len(order) != len(set(order)):
        _fail("blinder_sculpt_layers order must list each layer once.", PROP, {})
    count = len(mesh.vertices)
    if mesh.attributes.get(BASE_ATTR) is None:
        _fail(f"Missing sculpt attribute {BASE_ATTR!r}.", BASE_ATTR, {"attribute": BASE_ATTR})
    base = _read_vectors(mesh, BASE_ATTR, count)
    layers: dict[str, Layer] = {}
    for name in order:
        info = stored[name]
        if not isinstance(info, dict):
            _fail(f"Layer {name!r} metadata must be an object.", f"{PROP}.{name}", {})
        extra = sorted(set(info) - {"strength", "enabled"})
        if extra:
            _fail(
                f"Unknown key {extra[0]!r}. Valid keys: ['enabled', 'strength'].",
                f"{PROP}.{name}.{extra[0]}",
                {"valid_keys": ["enabled", "strength"], "unknown": extra},
            )
        strength = info.get("strength", 1.0)
        enabled = info.get("enabled", True)
        if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not np.isfinite(strength):
            _fail(f"Layer {name!r} strength must be a finite number from 0 to 1.", f"{PROP}.{name}.strength", {})
        if not 0.0 <= float(strength) <= 1.0:
            _fail(f"Layer {name!r} strength must be from 0 to 1.", f"{PROP}.{name}.strength", {})
        if not isinstance(enabled, bool):
            _fail(f"Layer {name!r} enabled must be a boolean.", f"{PROP}.{name}.enabled", {})
        layers[name] = Layer(name, float(strength), enabled, _read_vectors(mesh, attribute_name(name), count))
    return Stack(base=base, order=list(order), layers=layers)


def read_stack(obj) -> Stack | None:
    return _read_mesh(obj.data)


def sculpt_origin(obj, layer_name: str) -> tuple[np.ndarray, bool]:
    """Positions the op starts from, and whether an existing layer is being edited."""
    live = _read_co(obj.data)
    stack = read_stack(obj)
    if stack is None or layer_name not in stack.layers:
        return live, False
    return positions_without(stack, layer_name), True


def _clear_storage(mesh, positions: np.ndarray) -> None:
    stale = [attr.name for attr in mesh.attributes if _owns(attr.name)]
    for name in stale:
        mesh.attributes.remove(mesh.attributes[name])
    if PROP in mesh.keys():
        del mesh[PROP]
    _write_co(mesh, positions)


def write_stack(obj, stack: Stack, positions: np.ndarray | None = None) -> np.ndarray:
    """Write attributes, metadata, and coordinates. An empty stack clears storage."""
    mesh = obj.data
    if not stack.order:
        base = stack.base if positions is None else positions
        _clear_storage(mesh, np.array(base, dtype=np.float32, copy=True))
        return _read_co(mesh)
    if positions is None:
        positions = evaluate_positions(stack.base, _sequence(stack))
    keep = {BASE_ATTR, *(attribute_name(name) for name in stack.order)}
    stale = [attr.name for attr in mesh.attributes if _owns(attr.name) and attr.name not in keep]
    for name in stale:
        mesh.attributes.remove(mesh.attributes[name])
    _write_vectors(mesh, BASE_ATTR, stack.base)
    for name in stack.order:
        _write_vectors(mesh, attribute_name(name), stack.layers[name].displacement)
    mesh[PROP] = _dump_meta(stack)
    _write_co(mesh, positions)
    return _read_co(mesh)


def _delta(origin: np.ndarray, written: np.ndarray) -> np.ndarray:
    return (written.astype(np.float64) - origin.astype(np.float64)).astype(np.float32)


def store_displacement(obj, origin: np.ndarray, written: np.ndarray, layer_name: str, editing: bool) -> None:
    """Store one call's net displacement and leave coordinates at the evaluated stack."""
    delta = _delta(origin, written)
    stack = read_stack(obj)
    if stack is None:
        stack = Stack(base=np.array(origin, dtype=np.float32, copy=True), order=[], layers={})
    if editing or layer_name in stack.layers:
        stack.layers[layer_name].displacement = delta
    else:
        stack.order.append(layer_name)
        stack.layers[layer_name] = Layer(layer_name, 1.0, True, delta)
    write_stack(obj, stack, evaluate_positions(stack.base, _sequence(stack)))


def absorb_base(obj, live: np.ndarray, written: np.ndarray) -> None:
    """Add a layer-less sculpt to the stored base and write ``written`` as the coordinates."""
    stack = read_stack(obj)
    if stack is None:
        return
    stack.base = (stack.base.astype(np.float64) + _delta(live, written).astype(np.float64)).astype(np.float32)
    write_stack(obj, stack, np.array(written, dtype=np.float32, copy=True))


def to_document(stack: Stack) -> dict:
    """Scene IR object: base, and layers in order with strength, enabled, and displacement."""
    return {
        "base": stack.base.astype(np.float64).tolist(),
        "layers": [
            {
                "name": name,
                "strength": float(stack.layers[name].strength),
                "enabled": bool(stack.layers[name].enabled),
                "displacement": stack.layers[name].displacement.astype(np.float64).tolist(),
            }
            for name in stack.order
        ],
    }


def document_from_mesh(mesh) -> dict | None:
    try:
        stack = _read_mesh(mesh)
    except InputError as exc:
        raise ValueError(exc.message) from exc
    if stack is None:
        return None
    return to_document(stack)


def _finite_vec(value, label: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise TypeError(f"{label} must be a [x, y, z] list")
    numbers = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise TypeError(f"{label} must be three finite numbers")
        number = float(item)
        if not np.isfinite(number):
            raise ValueError(f"{label} must be three finite numbers")
        numbers.append(number)
    return numbers


def validate_document(mesh_name: str, payload, nverts: int) -> None:
    """Validate a Scene IR ``sculpt_layers`` object. Raises ValueError or TypeError."""
    label = f"Mesh {mesh_name!r} sculpt_layers"
    if not isinstance(payload, dict):
        raise TypeError(f"{label} must be an object with base and layers")
    unknown = sorted(set(payload) - set(_DOCUMENT_KEYS))
    if unknown:
        raise ValueError(f"{label} has unknown key {unknown[0]!r}. Valid keys: {list(_DOCUMENT_KEYS)}.")
    if "base" not in payload or "layers" not in payload:
        raise ValueError(f"{label} requires base and layers.")
    base = payload["base"]
    layers = payload["layers"]
    if not isinstance(base, list) or len(base) != nverts:
        raise ValueError(f"{label} base length {len(base) if isinstance(base, list) else 'invalid'} != vertex count {nverts}")
    for index, item in enumerate(base):
        _finite_vec(item, f"{label} base[{index}]")
    if not isinstance(layers, list) or not layers:
        raise ValueError(f"{label} layers must be a non-empty list")
    seen: set[str] = set()
    for index, item in enumerate(layers):
        path = f"{label} layers[{index}]"
        if not isinstance(item, dict):
            raise TypeError(f"{path} must be an object")
        extra = sorted(set(item) - set(_LAYER_KEYS))
        if extra:
            raise ValueError(f"{path} has unknown key {extra[0]!r}. Valid keys: {list(_LAYER_KEYS)}.")
        missing = [key for key in _LAYER_KEYS if key not in item]
        if missing:
            raise ValueError(f"{path} is missing {missing}")
        name = item["name"]
        try:
            validate_layer_name(name, path)
        except InputError as exc:
            raise ValueError(exc.message) from exc
        if name in seen:
            raise ValueError(f"{label} layer name {name!r} is repeated")
        seen.add(name)
        strength = item["strength"]
        if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not np.isfinite(float(strength)):
            raise TypeError(f"{path} strength must be a finite number from 0 to 1")
        if not 0.0 <= float(strength) <= 1.0:
            raise ValueError(f"{path} strength must be from 0 to 1")
        if not isinstance(item["enabled"], bool):
            raise TypeError(f"{path} enabled must be a boolean")
        displacement = item["displacement"]
        if not isinstance(displacement, list) or len(displacement) != nverts:
            raise ValueError(
                f"{path} displacement length {len(displacement) if isinstance(displacement, list) else 'invalid'} != vertex count {nverts}"
            )
        for vertex, vec in enumerate(displacement):
            _finite_vec(vec, f"{path} displacement[{vertex}]")


def stack_from_document(payload) -> Stack:
    base = np.asarray(
        [tuple(float(component) for component in row) for row in payload["base"]],
        dtype=np.float32,
    )
    order: list[str] = []
    layers: dict[str, Layer] = {}
    for item in payload["layers"]:
        name = str(item["name"])
        displacement = np.asarray(
            [tuple(float(component) for component in row) for row in item["displacement"]],
            dtype=np.float32,
        )
        order.append(name)
        layers[name] = Layer(name, float(item["strength"]), bool(item["enabled"]), displacement)
    return Stack(base=base, order=order, layers=layers)


def apply_document(obj, payload) -> None:
    """Install a Scene IR stack and set coordinates to the evaluated mesh."""
    stack = stack_from_document(payload)
    count = len(obj.data.vertices)
    if stack.base.shape[0] != count:
        raise ValueError(
            f"Mesh {obj.name!r} sculpt_layers base length {stack.base.shape[0]} != vertex count {count}"
        )
    write_stack(obj, stack, evaluate_positions(stack.base, _sequence(stack)))


def hide_for_export(objects) -> list[tuple]:
    """Remove ``blinder_sculpt_layers`` for the duration of an export. Attributes stay; USD skips dot names."""
    saved = []
    seen = set()
    for obj in objects:
        if getattr(obj, "type", None) != "MESH":
            continue
        mesh = obj.data
        ident = mesh.as_pointer() if hasattr(mesh, "as_pointer") else id(mesh)
        if ident in seen or not hasattr(mesh, "keys") or PROP not in mesh.keys():
            seen.add(ident)
            continue
        seen.add(ident)
        saved.append((mesh, mesh[PROP]))
        del mesh[PROP]
    return saved


def restore_after_export(saved: list[tuple]) -> None:
    for mesh, value in saved:
        mesh[PROP] = value


def _require_stack(obj) -> Stack:
    stack = read_stack(obj)
    if stack is None or not stack.order:
        _fail("This mesh has no sculpt layers.", "layer", {"layers": []})
    return stack


def _require_known(stack: Stack, names: list[str], path: str) -> None:
    missing = [name for name in names if name not in stack.layers]
    if missing:
        _fail(
            f"Unknown layer {missing[0]!r}. Layers: {list(stack.order)}.",
            path,
            {"layers": list(stack.order), "missing": missing},
        )


def _strength_value(value, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        _fail("strength must be a finite number from 0 to 1.", path, {})
    if not 0.0 <= float(value) <= 1.0:
        _fail("strength must be a finite number from 0 to 1.", path, {})
    return float(value)


def _name_list(value, path: str) -> list[str]:
    if not isinstance(value, list) or not value:
        _fail(f"{path} must be a non-empty list of layer names.", path, {})
    names = []
    for index, item in enumerate(value):
        names.append(validate_layer_name(item, f"{path}[{index}]"))
    return names


def _apply_set(stack: Stack, keys: dict) -> None:
    if "layer" not in keys:
        _fail("set needs a layer name.", "layer", {})
    name = validate_layer_name(keys["layer"], "layer")
    if "strength" not in keys and "enabled" not in keys:
        _fail("set needs strength, enabled, or both.", "set", {"valid_keys": ["enabled", "layer", "strength"]})
    _require_known(stack, [name], "layer")
    layer = stack.layers[name]
    if "strength" in keys:
        layer.strength = _strength_value(keys["strength"], "strength")
    if "enabled" in keys:
        if not isinstance(keys["enabled"], bool):
            _fail("enabled must be a boolean.", "enabled", {})
        layer.enabled = keys["enabled"]


def _apply_reorder(stack: Stack, keys: dict) -> None:
    if "order" not in keys:
        _fail("reorder needs the full ordered name list.", "order", {})
    order = keys["order"]
    if not isinstance(order, list):
        _fail("order must be a list of layer names.", "order", {})
    names = [validate_layer_name(item, f"order[{index}]") for index, item in enumerate(order)]
    if len(names) != len(set(names)) or set(names) != set(stack.order):
        _fail(
            f"reorder needs each existing layer once. Layers: {list(stack.order)}.",
            "order",
            {"layers": list(stack.order)},
        )
    stack.order = names


def _apply_rename(stack: Stack, keys: dict) -> None:
    if "layer" not in keys or "name" not in keys:
        _fail("rename needs layer and name.", "rename", {"valid_keys": ["layer", "name"]})
    old = validate_layer_name(keys["layer"], "layer")
    new = validate_layer_name(keys["name"], "name")
    _require_known(stack, [old], "layer")
    if new != old and new in stack.layers:
        _fail(f"Layer {new!r} already exists.", "name", {"layers": list(stack.order)})
    if new == old:
        return
    layer = stack.layers.pop(old)
    layer.name = new
    stack.layers[new] = layer
    stack.order = [new if item == old else item for item in stack.order]


def _delete_names(keys: dict) -> list[str]:
    names: list[str] = []
    if "layer" in keys and keys["layer"] is not None:
        names.append(validate_layer_name(keys["layer"], "layer"))
    if "layers" in keys and keys["layers"] is not None:
        names.extend(_name_list(keys["layers"], "layers"))
    if not names:
        _fail("delete needs layer or layers.", "layer", {"valid_keys": ["layer", "layers"]})
    if len(names) != len(set(names)):
        _fail("delete names must be unique.", "layers", {})
    return names


def _apply_delete(stack: Stack, keys: dict) -> None:
    names = _delete_names(keys)
    _require_known(stack, names, "layer" if "layer" in keys else "layers")
    gone = set(names)
    for name in names:
        del stack.layers[name]
    stack.order = [name for name in stack.order if name not in gone]


def _apply_merge(stack: Stack, keys: dict) -> None:
    if "layers" not in keys or "name" not in keys:
        _fail("merge needs layers and name.", "merge", {"valid_keys": ["layers", "name"]})
    names = _name_list(keys["layers"], "layers")
    result = validate_layer_name(keys["name"], "name")
    if len(names) < 2:
        _fail("merge needs at least two layers.", "layers", {})
    if len(names) != len(set(names)):
        _fail("merge names must be unique.", "layers", {})
    _require_known(stack, names, "layers")
    if result in stack.layers and result not in names:
        _fail(f"Layer {result!r} already exists.", "name", {"layers": list(stack.order)})
    acc = np.zeros_like(stack.base, dtype=np.float64)
    any_enabled = False
    for name in names:
        layer = stack.layers[name]
        if layer.enabled and layer.strength != 0.0:
            acc = acc + float(layer.strength) * layer.displacement.astype(np.float64)
            any_enabled = True
    first = min(stack.order.index(name) for name in names)
    gone = set(names)
    for name in names:
        del stack.layers[name]
    stack.order = [name for name in stack.order if name not in gone]
    stack.order.insert(first, result)
    stack.layers[result] = Layer(result, 1.0, any_enabled, acc.astype(np.float32))


def _position_rows(values: np.ndarray) -> list[tuple[float, float, float]]:
    rows = np.ascontiguousarray(values, dtype=np.float32)
    return [(float(row[0]), float(row[1]), float(row[2])) for row in rows]


def _key_coordinates(block, count: int) -> np.ndarray:
    data = np.empty((count, 3), dtype=np.float32)
    if count:
        block.data.foreach_get("co", data.ravel())
    return data


def _full_positions(base: np.ndarray, displacement: np.ndarray) -> np.ndarray:
    return (base.astype(np.float64) + displacement.astype(np.float64)).astype(np.float32)


def _apply_to_shape_key(obj, stack: Stack, keys: dict) -> None:
    """Copy one layer into a relative shape key. Does not write ``co`` or the layer."""
    if "layer" not in keys:
        _fail("to_shape_key needs a layer name.", "layer", {})
    name = validate_layer_name(keys["layer"], "layer")
    _require_known(stack, [name], "layer")
    if name == "Basis":
        _fail(
            "Shape key name 'Basis' is reserved for the sculpt base.",
            "layer",
            {"shape_key": "Basis"},
        )
    mesh = obj.data
    shape_keys = mesh.shape_keys
    blocks = None if shape_keys is None else shape_keys.key_blocks
    if blocks is not None and name in blocks:
        _fail(
            f"Shape key {name!r} already exists.",
            "layer",
            {"shape_keys": [block.name for block in blocks]},
        )
    if blocks is not None:
        reference = shape_keys.reference_key
        if reference is None or reference.name != "Basis":
            _fail(
                "The reference shape key must be named Basis.",
                "layer",
                {"reference": None if reference is None else reference.name},
            )
    layer = stack.layers[name]
    full = _full_positions(stack.base, layer.displacement)
    from ..shape_keys import edit_shape_key

    try:
        edit_shape_key(
            obj.name,
            "add",
            name=name,
            value=float(layer.strength),
            positions=_position_rows(full),
        )
        edit_shape_key(obj.name, "set", name="Basis", positions=_position_rows(stack.base))
    except (TypeError, ValueError) as exc:
        _fail(str(exc), "layer", {})


def _apply_from_shape_key(obj, keys: dict) -> Stack:
    """Store one Basis-relative shape key as a layer. Does not write coordinates."""
    if "layer" not in keys:
        _fail("from_shape_key needs a shape key name.", "layer", {})
    name = validate_layer_name(keys["layer"], "layer")
    mesh = obj.data
    shape_keys = mesh.shape_keys
    available = [] if shape_keys is None else [block.name for block in shape_keys.key_blocks]
    if shape_keys is None or name not in shape_keys.key_blocks:
        _fail(
            f"Shape key {name!r} is not on {obj.name!r}.",
            "layer",
            {"shape_keys": available},
        )
    block = shape_keys.key_blocks[name]
    if block.mute:
        _fail(f"Shape key {name!r} is muted.", "layer", {})
    group = block.vertex_group
    if group:
        _fail(
            f"Shape key {name!r} uses vertex group {group!r}.",
            "layer",
            {"vertex_group": group},
        )
    reference = shape_keys.reference_key
    relative = block.relative_key
    # RNA wrappers do not compare by identity, so the Basis check is by name.
    if (
        reference is None
        or reference.name != "Basis"
        or relative is None
        or relative.name != "Basis"
        or block.name == "Basis"
    ):
        _fail(
            f"Shape key {name!r} is not relative to Basis.",
            "layer",
            {"relative_key": None if relative is None else relative.name},
        )
    count = len(mesh.vertices)
    if len(block.data) != count or len(reference.data) != count:
        _fail(
            f"Shape key {name!r} has {len(block.data)} vertices, mesh has {count}.",
            "layer",
            {"vertices": count, "shape_key_vertices": len(block.data)},
        )
    basis = _key_coordinates(reference, count)
    shaped = _key_coordinates(block, count)
    displacement = (shaped.astype(np.float64) - basis.astype(np.float64)).astype(np.float32)
    strength = _strength_value(block.value, "layer")
    stack = read_stack(obj)
    if stack is None:
        stack = Stack(base=np.array(basis, dtype=np.float32, copy=True), order=[], layers={})
    elif stack.base.shape[0] != count:
        _fail(
            f"Sculpt base has {stack.base.shape[0]} vertices, mesh has {count}.",
            "layer",
            {"vertices": count},
        )
    if name in stack.layers:
        layer = stack.layers[name]
        layer.displacement = displacement
        layer.strength = strength
        layer.enabled = True
    else:
        stack.order.append(name)
        stack.layers[name] = Layer(name, strength, True, displacement)
    return stack


def _apply_bake(obj, stack: Stack, keys: dict) -> Stack | None:
    if "layers" in keys and keys["layers"] is not None:
        names = _name_list(keys["layers"], "layers")
        if len(names) != len(set(names)):
            _fail("bake names must be unique.", "layers", {})
        _require_known(stack, names, "layers")
    else:
        names = list(stack.order)
    captured = _read_co(obj.data)
    acc = stack.base.astype(np.float64)
    chosen = set(names)
    for name in stack.order:
        if name not in chosen:
            continue
        layer = stack.layers[name]
        if layer.enabled and layer.strength != 0.0:
            acc = acc + float(layer.strength) * layer.displacement.astype(np.float64)
    for name in names:
        del stack.layers[name]
    stack.order = [name for name in stack.order if name not in chosen]
    stack.base = acc.astype(np.float32)
    if not stack.order:
        _clear_storage(obj.data, captured)
        return None
    write_stack(obj, stack, captured)
    return stack


def layers(object: str, action: str, **keys):
    """Run one ``blinder_sculpt_layers`` action. Returns the layer list, or ``{ok: false, error}``."""
    from .measure import _lookup

    try:
        if not isinstance(action, str):
            _fail(f"Unknown action {action!r}. Valid actions: {list(ACTIONS)}.", "action", {"valid": list(ACTIONS)})
        if action not in ACTIONS:
            _fail(
                f"Unknown action {action!r}. Valid actions: {list(ACTIONS)}.",
                "action",
                {"valid": list(ACTIONS)},
            )
        allowed = set(_ACTION_KEYS[action]) - {"object", "action"}
        unknown = sorted(set(keys) - allowed)
        if unknown:
            _fail(
                f"Unknown key {unknown[0]!r}. Valid keys: {list(_ACTION_KEYS[action])}.",
                unknown[0],
                {"valid_keys": list(_ACTION_KEYS[action]), "unknown": unknown},
            )
        obj = _lookup(object, "object")
        if action == "list":
            return _response(obj, read_stack(obj))
        if action == "to_shape_key":
            stack = _require_stack(obj)
            _apply_to_shape_key(obj, stack, keys)
            return _response(obj, stack)
        if action == "from_shape_key":
            stack = _apply_from_shape_key(obj, keys)
            write_stack(obj, stack, evaluate_positions(stack.base, _sequence(stack)))
            return _response(obj, stack)
        if action == "bake":
            stack = read_stack(obj)
            if stack is None or not stack.order:
                if "layers" in keys and keys["layers"] is not None:
                    _fail("This mesh has no sculpt layers.", "layers", {"layers": []})
                return _response(obj, None)
            baked = _apply_bake(obj, stack, keys)
            return _response(obj, baked)
        stack = _require_stack(obj)
        if action == "set":
            _apply_set(stack, keys)
        elif action == "reorder":
            _apply_reorder(stack, keys)
        elif action == "rename":
            _apply_rename(stack, keys)
        elif action == "delete":
            _apply_delete(stack, keys)
        elif action == "merge":
            _apply_merge(stack, keys)
        else:
            _fail(f"Unknown action {action!r}. Valid actions: {list(ACTIONS)}.", "action", {"valid": list(ACTIONS)})
        if stack.order:
            write_stack(obj, stack, evaluate_positions(stack.base, _sequence(stack)))
            return _response(obj, stack)
        write_stack(obj, stack, evaluate_positions(stack.base, []))
        return _response(obj, None)
    except InputError as exc:
        return exc.as_dict()
