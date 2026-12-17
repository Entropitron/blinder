# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Named sculpt masks and face sets stored on the mesh.

A mask is the float point attribute ``.sculpt_mask_<name>`` with weights in
``[0, 1]``. Order and names live in one JSON custom property,
``blinder_sculpt_masks``: ``{"order": ["cap", "belt"]}``. The names are that
order. Attribute names must fit in 63 UTF-8 bytes.

Face sets are the integer face attribute ``.sculpt_face_set``. ``0`` means
none. Connected components of the mesh (vertex-connected polygon shells)
are written as ``1..count``.

``{"field": name}`` reads a stored mask. Attribute regions
``curvature``, ``cavity``, ``height``, and ``normal_dir`` are computed from
the current mesh. See ``attribute_weights``.

Export is opt-in. ``action: "export"`` copies each requested mask to
``_sculpt_mask_<name>`` for that call, writes the file, then removes the
copy. The leading underscore is what lets glTF export it as a custom
attribute. glTF stores the accessor as ``_SCULPT_MASK_<NAME>`` because the
exporter uppercases custom attribute names. USD writes the primvar
``_sculpt_mask_<name>``. Default ``export_asset`` does not write
``.sculpt_mask_`` or ``_sculpt_mask_`` attributes. This module does not
change ``.sculpt_*`` layer attributes.

``renders`` on any action draws ``heatmap_disp`` or ``mask:<name>`` through
the attribute render. ``inspect`` accepts ``renders`` beside its other
arguments. The mask attribute is not copied to a colour attribute.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

import numpy as np

from .mesh import MeshArrays
from .regions import InputError, length_m

PREFIX = ".sculpt_mask_"
EXPORT_PREFIX = "_sculpt_mask_"
PROP = "blinder_sculpt_masks"
FACE_SET_ATTR = ".sculpt_face_set"
ATTR_MAX = 63
ACTIONS = ("create", "combine", "edit", "inspect", "list", "delete", "face_sets", "export")
_COMBINE_OPS = ("add", "max", "min", "sub")
_EDIT_OPS = ("clear", "invert", "replace")
_GLTF_EXTENSIONS = {".glb", ".gltf"}
_ATTRIBUTE_KINDS = ("cavity", "curvature", "height", "normal_dir")
_ATTRIBUTE_KEYS = {
    "curvature": ("scale",),
    "cavity": ("scale",),
    "height": ("axis",),
    "normal_dir": ("direction", "cone_deg"),
}
_ACTION_KEYS = {
    "create": ("object", "action", "name", "region", "renders"),
    "combine": ("object", "action", "name", "op", "masks", "renders"),
    "edit": ("object", "action", "name", "op", "region", "renders"),
    "inspect": ("object", "action", "name", "renders"),
    "list": ("object", "action", "renders"),
    "delete": ("object", "action", "name", "renders"),
    "face_sets": ("object", "action", "renders"),
    "export": ("object", "action", "filepath", "masks", "renders"),
}

DESCRIPTION = (
    "Create, combine, edit, and inspect named sculpt masks and face sets on one mesh. "
    "A stored mask is the float point attribute .sculpt_mask_<name> with weights from 0 to 1. "
    "Order and names are JSON on the mesh custom property blinder_sculpt_masks. "
    "The names are the order list. Attribute names must fit in 63 UTF-8 bytes. "
    "Regions accept {field: name} and use that stored mask as vertex weights, "
    "the same weights as the region that created the mask. "
    "A missing mask name is INVALID_PARAM and lists the mask names. "
    "Attribute regions read the current mesh and return weights from 0 to 1. "
    "curvature is clip(|H| * scale, 0, 1), where H is the Meyer mean curvature "
    "(about 2/radius on a sphere with outward normals) and scale defaults to the mean edge length. "
    "cavity keeps only the negative part of H, so a convex sphere stays near 0. "
    "height normalizes position along an axis (default +Z) from the mesh minimum to the maximum. "
    "normal_dir is clip(dot(vertex normal, direction), 0, 1). cone_deg, when set, falls from 1 at the direction to 0 at that angle. "
    "A geodesic region is {seeds, radius} and walks the edge graph with Dijkstra out to radius. "
    "metric is edge_graph. It does not cross a gap that a Euclidean ball of the same radius does cross. "
    "A face set is the integer face attribute .sculpt_face_set. 0 means none. "
    "Connected components of the mesh become face sets 1..count, and the tool reports the count. "
    "Actions: create, combine, edit, inspect, list, delete, face_sets, and export. "
    "list returns the mask names in stored order and does not take a name. "
    "create stores a region under name. combine op is min, max, sub, or add. sub is the first mask minus the second. "
    "edit op is invert, clear, or replace. replace takes a region. "
    "export writes a mask into the file only when this action is asked. "
    "The opt-in export name is _sculpt_mask_<name>: the mask is copied to that attribute for the call, the file is written, and the copy is removed. "
    "The leading underscore is what makes it a glTF custom attribute. "
    "glTF stores the accessor as _SCULPT_MASK_<NAME> because the exporter uppercases custom attribute names. "
    "USD writes the primvar _sculpt_mask_<name>. "
    "Default export does not write .sculpt_mask_ attributes or _sculpt_mask_ attributes, and does not change .sculpt_* layer attributes. "
    "Unknown keys are rejected with the valid list and leave the mesh unchanged. "
    "Optional renders is a list of {mode, path, w, h}, the same heatmap_disp and mask:<name> renders as blinder_sculpt. "
    "Omitted attribute_range stretches a mask's own min and max across the palette. "
    "They call the attribute render mode. inspect accepts renders beside name and does not otherwise change its result. "
    "A missing mask name in renders is INVALID_PARAM and lists the masks that exist. "
    "The mask attribute is not copied and is still on the mesh after the render. "
    "When renders is omitted, the result has no renders key."
)


@dataclass
class MaskStore:
    order: list[str] = field(default_factory=list)
    weights: dict[str, np.ndarray] = field(default_factory=dict)


def attribute_name(name: str) -> str:
    return f"{PREFIX}{name}"


def export_attribute_name(name: str) -> str:
    return f"{EXPORT_PREFIX}{name}"


def _fail(message: str, path: str, details: dict | None = None) -> None:
    raise InputError("INVALID_PARAM", message, path, details or {})


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _finite(value, path: str) -> float:
    if not _is_number(value) or not np.isfinite(value):
        _fail(f"Expected a finite number at {path}.", path, {})
    return float(value)


def _vec3(value, path: str) -> np.ndarray:
    if not isinstance(value, list) or len(value) != 3 or not all(_is_number(item) for item in value):
        _fail(f"Expected [x, y, z] at {path}.", path, {})
    vector = np.array([float(item) for item in value], dtype=np.float64)
    if not np.all(np.isfinite(vector)):
        _fail(f"Expected a finite [x, y, z] at {path}.", path, {})
    return vector


def _unit(value, path: str) -> np.ndarray:
    vector = _vec3(value, path)
    length = float(np.linalg.norm(vector))
    if length == 0.0:
        _fail(f"{path} must be a non-zero vector.", path, {})
    return vector / length


def validate_mask_name(name: str, path: str) -> str:
    """Reject an empty name or one that does not fit in a 63-byte attribute name."""
    if not isinstance(name, str) or name == "":
        _fail("mask name must be a non-empty string.", path, {})
    if "\x00" in name:
        _fail("mask name must not contain a NUL byte.", path, {})
    for label, attr in (("stored", attribute_name(name)), ("export", export_attribute_name(name))):
        size = len(attr.encode("utf-8"))
        if size > ATTR_MAX:
            _fail(
                f"mask name {name!r} does not fit in a 63-byte attribute name. {attr!r} is {size} UTF-8 bytes.",
                path,
                {"attribute": attr, "bytes": size, "max_bytes": ATTR_MAX, "which": label},
            )
    return name


def _read_floats(mesh, name: str, count: int) -> np.ndarray:
    attr = mesh.attributes.get(name)
    if attr is None or attr.data_type != "FLOAT" or attr.domain != "POINT" or len(attr.data) != count:
        _fail(f"Missing sculpt mask attribute {name!r}.", name, {"attribute": name})
    data = np.empty(count, dtype=np.float32)
    if count:
        attr.data.foreach_get("value", data.ravel())
    return data


def _write_floats(mesh, name: str, values: np.ndarray) -> None:
    attr = mesh.attributes.get(name)
    if attr is not None and (attr.data_type != "FLOAT" or attr.domain != "POINT" or len(attr.data) != len(values)):
        mesh.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = mesh.attributes.new(name=name, type="FLOAT", domain="POINT")
    if len(values):
        attr.data.foreach_set("value", np.ascontiguousarray(values, dtype=np.float32).ravel())


def _write_face_ints(mesh, values: np.ndarray) -> None:
    attr = mesh.attributes.get(FACE_SET_ATTR)
    if attr is not None and (attr.data_type != "INT" or attr.domain != "FACE" or len(attr.data) != len(values)):
        mesh.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = mesh.attributes.new(name=FACE_SET_ATTR, type="INT", domain="FACE")
    if len(values):
        attr.data.foreach_set("value", np.ascontiguousarray(values, dtype=np.int32).ravel())


def _as_weights(values: np.ndarray, path: str) -> np.ndarray:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1 or not np.all(np.isfinite(array)):
        _fail("Mask weights must be finite.", path, {})
    return np.clip(array, 0.0, 1.0).astype(np.float32)


def _read_store(mesh) -> MaskStore:
    if PROP not in mesh.keys():
        return MaskStore()
    raw = mesh[PROP]
    if not isinstance(raw, str) or not raw:
        _fail("blinder_sculpt_masks must be a JSON string.", PROP, {})
    try:
        meta = json.loads(raw)
    except ValueError as exc:
        _fail("blinder_sculpt_masks must be a JSON object.", PROP, {"error": str(exc)})
    if not isinstance(meta, dict):
        _fail("blinder_sculpt_masks must be a JSON object.", PROP, {})
    unknown = sorted(set(meta) - {"order"})
    if unknown:
        _fail(
            f"Unknown key {unknown[0]!r}. Valid keys: ['order'].",
            PROP,
            {"valid_keys": ["order"], "unknown": unknown},
        )
    order = meta.get("order")
    if not isinstance(order, list) or not all(isinstance(item, str) for item in order):
        _fail("blinder_sculpt_masks order must be a list of mask names.", PROP, {})
    if len(order) != len(set(order)):
        _fail("blinder_sculpt_masks order must list each mask once.", PROP, {})
    count = len(mesh.vertices)
    weights: dict[str, np.ndarray] = {}
    for name in order:
        validate_mask_name(name, PROP)
        weights[name] = _read_floats(mesh, attribute_name(name), count)
    return MaskStore(order=list(order), weights=weights)


def _write_store(obj, store: MaskStore) -> None:
    mesh = obj.data
    count = len(mesh.vertices)
    keep = {attribute_name(name) for name in store.order}
    stale = [attr.name for attr in mesh.attributes if attr.name.startswith(PREFIX) and attr.name not in keep]
    for name in stale:
        mesh.attributes.remove(mesh.attributes[name])
    for name in store.order:
        values = store.weights[name]
        if values.shape != (count,):
            _fail(
                f"Mask {name!r} has {values.shape[0]} weights for {count} vertices.",
                name,
                {"vertices": count, "weights": int(values.shape[0])},
            )
        _write_floats(mesh, attribute_name(name), values)
    if store.order:
        mesh[PROP] = json.dumps({"order": list(store.order)}, separators=(",", ":"))
    elif PROP in mesh.keys():
        del mesh[PROP]
    mesh.update()


def _stats(values: np.ndarray) -> dict:
    if len(values) == 0:
        low = 0.0
        high = 0.0
    else:
        low = float(values.min())
        high = float(values.max())
    return {
        "verts_nonzero": int(np.count_nonzero(values > 0.0)),
        "verts_full": int(np.count_nonzero(values >= 0.999)),
        "min": low,
        "max": high,
    }


def _mask_rows(store: MaskStore) -> list[dict]:
    return [
        {"name": name, "attribute": attribute_name(name), **_stats(store.weights[name])}
        for name in store.order
    ]


def _read_face_ids(mesh) -> np.ndarray | None:
    attr = mesh.attributes.get(FACE_SET_ATTR)
    count = len(mesh.polygons)
    if attr is None:
        return None
    if attr.data_type != "INT" or attr.domain != "FACE" or len(attr.data) != count:
        _fail(
            f"{FACE_SET_ATTR} must be an integer face attribute of length {count}.",
            FACE_SET_ATTR,
            {"attribute": FACE_SET_ATTR},
        )
    data = np.empty(count, dtype=np.int32)
    if count:
        attr.data.foreach_get("value", data)
    return data


def _face_summary(mesh) -> dict:
    ids = _read_face_ids(mesh)
    if ids is None:
        return {"attribute": FACE_SET_ATTR, "present": False, "count": 0, "ids": []}
    positive = np.unique(ids[ids > 0]) if len(ids) else np.zeros(0, dtype=np.int32)
    listed = [int(item) for item in positive.tolist()]
    return {"attribute": FACE_SET_ATTR, "present": True, "count": len(listed), "ids": listed}


def _response(obj, store: MaskStore, extra: dict | None = None) -> dict:
    payload = {
        "ok": True,
        "object": obj.name,
        "masks": _mask_rows(store),
        "face_sets": _face_summary(obj.data),
    }
    if extra:
        payload.update(extra)
    return payload


def _require_known(store: MaskStore, names: list[str], path: str) -> None:
    missing = [name for name in names if name not in store.weights]
    if missing:
        _fail(
            f"Unknown mask {missing[0]!r}. Masks: {list(store.order)}.",
            path,
            {"masks": list(store.order), "missing": missing},
        )


def _name_list(value, path: str) -> list[str]:
    if not isinstance(value, list) or not value:
        _fail(f"{path} must be a non-empty list of mask names.", path, {})
    names = [validate_mask_name(item, f"{path}[{index}]") for index, item in enumerate(value)]
    if len(names) != len(set(names)):
        _fail("mask names must be unique.", path, {})
    return names


def read_field_weights(obj, name, path: str) -> np.ndarray:
    """Weights of a stored mask. A missing name is ``INVALID_PARAM``."""
    store = _read_store(obj.data)
    available = list(store.order)
    if not isinstance(name, str) or name == "":
        _fail("field must be a non-empty mask name.", path, {"masks": available})
    try:
        validate_mask_name(name, path)
    except InputError as exc:
        exc.details.setdefault("masks", available)
        raise
    if name not in store.weights:
        _fail(f"Unknown mask {name!r}. Masks: {available}.", path, {"masks": available})
    return np.clip(store.weights[name].astype(np.float64), 0.0, 1.0)


def _surface_signals(positions: np.ndarray, triangles: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Signed Meyer mean curvature and area-weighted unit normals.

    ``H`` matches the mesh-stats convention: the cotangent vector
    ``K = 1/(2A) sum (cot α + cot β)(x_i - x_j)`` dotted with the outward
    unit normal. On a sphere this is about ``2/radius``. A cavity, where the
    surface bends against that normal, is negative. Degenerate vertices get
    curvature 0 and a zero normal.
    """
    count = int(positions.shape[0])
    signed = np.zeros(count, dtype=np.float64)
    normal = np.zeros((count, 3), dtype=np.float64)
    if count == 0 or len(triangles) == 0:
        return signed, normal
    index_i = triangles[:, 0]
    index_j = triangles[:, 1]
    index_k = triangles[:, 2]
    point_i = positions[index_i]
    point_j = positions[index_j]
    point_k = positions[index_k]
    edge_ij = point_j - point_i
    edge_ik = point_k - point_i
    edge_ji = point_i - point_j
    edge_jk = point_k - point_j
    edge_ki = point_i - point_k
    edge_kj = point_j - point_k

    def cot(left: np.ndarray, right: np.ndarray) -> np.ndarray:
        cross_norm = np.linalg.norm(np.cross(left, right), axis=1)
        dot = np.einsum("ij,ij->i", left, right)
        out = np.zeros(len(dot), dtype=np.float64)
        ok = cross_norm > 1e-16
        out[ok] = dot[ok] / cross_norm[ok]
        return out

    cot_i = cot(edge_ij, edge_ik)
    cot_j = cot(edge_ji, edge_jk)
    cot_k = cot(edge_ki, edge_kj)
    summed = np.zeros((count, 3), dtype=np.float64)
    np.add.at(summed, index_i, cot_k[:, None] * (point_i - point_j))
    np.add.at(summed, index_j, cot_k[:, None] * (point_j - point_i))
    np.add.at(summed, index_j, cot_i[:, None] * (point_j - point_k))
    np.add.at(summed, index_k, cot_i[:, None] * (point_k - point_j))
    np.add.at(summed, index_k, cot_j[:, None] * (point_k - point_i))
    np.add.at(summed, index_i, cot_j[:, None] * (point_i - point_k))
    cross = np.cross(edge_ij, edge_ik)
    area = 0.5 * np.linalg.norm(cross, axis=1)
    vertex_area = np.bincount(
        triangles.ravel(),
        weights=np.repeat(area / 3.0, 3),
        minlength=count,
    ).astype(np.float64)
    np.add.at(normal, index_i, cross)
    np.add.at(normal, index_j, cross)
    np.add.at(normal, index_k, cross)
    length = np.linalg.norm(normal, axis=1)
    usable = (vertex_area > 1e-16) & (length > 1e-16)
    if np.any(usable):
        mean_vector = summed[usable] / (2.0 * vertex_area[usable, None])
        unit = normal[usable] / length[usable, None]
        signed[usable] = np.einsum("ij,ij->i", mean_vector, unit)
        normal[usable] = unit
    normal[~usable] = 0.0
    signed = np.where(np.isfinite(signed), signed, 0.0)
    return signed, normal


def _attribute_spec(kind: str, value, path: str) -> dict:
    keys = _ATTRIBUTE_KEYS[kind]
    if value is True:
        spec: dict = {}
    elif isinstance(value, dict):
        unknown = sorted(set(value) - set(keys))
        if unknown:
            _fail(
                f"Unknown key {unknown[0]!r}. Valid keys: {list(keys)}.",
                path,
                {"valid_keys": list(keys), "unknown": unknown},
            )
        spec = value
    else:
        _fail(
            f"{kind} must be true or an object. Valid keys: {list(keys)}.",
            path,
            {"valid_keys": list(keys)},
        )
    if kind == "normal_dir" and "direction" not in spec:
        _fail("normal_dir requires direction.", path, {"required": ["direction"], "valid_keys": list(keys)})
    return spec


def _height_weights(positions: np.ndarray, axis: np.ndarray) -> np.ndarray:
    if len(positions) == 0:
        return np.zeros(0, dtype=np.float64)
    projected = positions @ axis
    low = float(projected.min())
    high = float(projected.max())
    span = high - low
    if span <= 1e-15:
        return np.zeros(len(positions), dtype=np.float64)
    return (projected - low) / span


def attribute_weights(kind: str, spec, mesh: MeshArrays, diagonal: float, path: str) -> np.ndarray:
    """Weights in ``[0, 1]`` for one attribute region."""
    if kind not in _ATTRIBUTE_KINDS:
        _fail(
            f"Unknown attribute region {kind!r}. Valid keys: {list(_ATTRIBUTE_KINDS)}.",
            path,
            {"valid_keys": list(_ATTRIBUTE_KINDS)},
        )
    body = _attribute_spec(kind, spec, path)
    if kind in ("curvature", "cavity"):
        signed, _normals = _surface_signals(mesh.positions, mesh.triangles)
        if "scale" in body:
            scale = length_m(body["scale"], diagonal, path + ".scale")
        else:
            scale = float(mesh.mean_edge_m)
        magnitude = np.abs(signed) if kind == "curvature" else np.maximum(-signed, 0.0)
        return np.clip(magnitude * scale, 0.0, 1.0)
    if kind == "height":
        axis = np.array([0.0, 0.0, 1.0], dtype=np.float64) if "axis" not in body else _unit(body["axis"], path + ".axis")
        return _height_weights(mesh.positions, axis)
    direction = _unit(body["direction"], path + ".direction")
    _signed, normals = _surface_signals(mesh.positions, mesh.triangles)
    dots = normals @ direction if len(normals) else np.zeros(0, dtype=np.float64)
    if "cone_deg" not in body:
        return np.clip(dots, 0.0, 1.0)
    cone = _finite(body["cone_deg"], path + ".cone_deg")
    if cone <= 0.0 or cone > 180.0:
        _fail("cone_deg must be in (0, 180].", path + ".cone_deg", {})
    usable = np.linalg.norm(normals, axis=1) > 0.0 if len(normals) else np.zeros(0, dtype=bool)
    angle = np.degrees(np.arccos(np.clip(dots, -1.0, 1.0)))
    weights = np.clip(1.0 - angle / cone, 0.0, 1.0)
    if len(weights):
        weights[~usable] = 0.0
    return weights


def _assign_face_sets(obj) -> None:
    from ..meshtools.components import face_component_ids

    mesh = obj.data
    face_count = len(mesh.polygons)
    ids = np.zeros(face_count, dtype=np.int32)
    if face_count:
        starts = np.empty(face_count, dtype=np.int32)
        totals = np.empty(face_count, dtype=np.int32)
        mesh.polygons.foreach_get("loop_start", starts)
        mesh.polygons.foreach_get("loop_total", totals)
        loops = np.empty(len(mesh.loops), dtype=np.int32)
        if len(loops):
            mesh.loops.foreach_get("vertex_index", loops)
        raw = face_component_ids(len(mesh.vertices), starts, totals, loops)
        valid = raw >= 0
        ids[valid] = raw[valid].astype(np.int32) + 1
    _write_face_ints(mesh, ids)
    mesh.update()


def hide_for_export(objects) -> list[tuple]:
    """Remove ``blinder_sculpt_masks`` for the duration of an export.

    Dot-prefixed mask attributes stay on the mesh. USD skips those names.
    The JSON property would otherwise become a USD custom attribute because
    custom-property export defaults on.
    """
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


def _store_weights(store: MaskStore, name: str, values: np.ndarray, path: str) -> None:
    weights = _as_weights(values, path)
    if name in store.weights:
        store.weights[name] = weights
        return
    store.order.append(name)
    store.weights[name] = weights


def _apply_create(obj, store: MaskStore, keys: dict) -> None:
    if "name" not in keys or "region" not in keys:
        _fail("create needs name and region.", "create", {"valid_keys": ["name", "region"]})
    name = validate_mask_name(keys["name"], "name")
    if name in store.weights:
        _fail(f"Mask {name!r} already exists.", "name", {"masks": list(store.order)})
    from .mesh import from_object
    from .regions import evaluate

    arrays = from_object(obj)
    weights = evaluate(keys["region"], arrays, obj, arrays.diagonal_m, "region")
    _store_weights(store, name, weights, "region")


def _apply_combine(store: MaskStore, keys: dict) -> None:
    if "name" not in keys or "op" not in keys or "masks" not in keys:
        _fail("combine needs name, op, and masks.", "combine", {"valid_keys": ["masks", "name", "op"]})
    name = validate_mask_name(keys["name"], "name")
    op = keys["op"]
    if not isinstance(op, str) or op not in _COMBINE_OPS:
        _fail(
            f"Unknown op {op!r}. Valid ops: {list(_COMBINE_OPS)}.",
            "op",
            {"valid": list(_COMBINE_OPS)},
        )
    names = _name_list(keys["masks"], "masks")
    if op == "sub" and len(names) != 2:
        _fail("sub needs exactly two masks.", "masks", {})
    if len(names) < 2:
        _fail("combine needs at least two masks.", "masks", {})
    _require_known(store, names, "masks")
    if name in store.weights and name not in names:
        _fail(f"Mask {name!r} already exists.", "name", {"masks": list(store.order)})
    stacked = np.stack([store.weights[item].astype(np.float64) for item in names], axis=0)
    if op == "min":
        values = np.min(stacked, axis=0)
    elif op == "max":
        values = np.max(stacked, axis=0)
    elif op == "add":
        values = np.sum(stacked, axis=0)
    else:
        values = stacked[0] - stacked[1]
    _store_weights(store, name, values, "masks")


def _apply_edit(obj, store: MaskStore, keys: dict) -> None:
    if "name" not in keys or "op" not in keys:
        _fail("edit needs name and op.", "edit", {"valid_keys": ["name", "op", "region"]})
    name = validate_mask_name(keys["name"], "name")
    op = keys["op"]
    if not isinstance(op, str) or op not in _EDIT_OPS:
        _fail(f"Unknown op {op!r}. Valid ops: {list(_EDIT_OPS)}.", "op", {"valid": list(_EDIT_OPS)})
    if op != "replace" and "region" in keys:
        _fail("region is only accepted when op is replace.", "region", {"valid_ops": ["replace"]})
    _require_known(store, [name], "name")
    current = store.weights[name].astype(np.float64)
    if op == "clear":
        values = np.zeros_like(current)
    elif op == "invert":
        values = 1.0 - current
    else:
        if "region" not in keys:
            _fail("replace needs a region.", "region", {})
        from .mesh import from_object
        from .regions import evaluate

        arrays = from_object(obj)
        values = evaluate(keys["region"], arrays, obj, arrays.diagonal_m, "region")
    _store_weights(store, name, values, "region" if op == "replace" else "op")


def _apply_delete(store: MaskStore, keys: dict) -> None:
    if "name" not in keys:
        _fail("delete needs a mask name.", "name", {})
    name = validate_mask_name(keys["name"], "name")
    _require_known(store, [name], "name")
    del store.weights[name]
    store.order = [item for item in store.order if item != name]


def _export_names(store: MaskStore, keys: dict) -> list[str]:
    if "masks" in keys and keys["masks"] is not None:
        names = _name_list(keys["masks"], "masks")
        _require_known(store, names, "masks")
        return names
    if not store.order:
        _fail("This mesh has no sculpt masks to export.", "masks", {"masks": []})
    return list(store.order)


def _borrow_export_attribute(mesh, export_name: str, values: np.ndarray):
    attr = mesh.attributes.get(export_name)
    saved = None
    if attr is not None:
        if attr.data_type != "FLOAT" or attr.domain != "POINT" or len(attr.data) != len(values):
            _fail(
                f"Attribute {export_name!r} already exists and is not a float point mask.",
                "filepath",
                {"attribute": export_name},
            )
        saved = _read_floats(mesh, export_name, len(values))
    _write_floats(mesh, export_name, values)
    return saved


def _restore_export_attribute(mesh, export_name: str, saved) -> None:
    attr = mesh.attributes.get(export_name)
    if attr is not None:
        mesh.attributes.remove(attr)
    if saved is not None:
        _write_floats(mesh, export_name, saved)


def _export_masks(obj, store: MaskStore, names: list[str], filepath: str) -> dict:
    if not isinstance(filepath, str) or filepath == "":
        _fail("filepath must be a non-empty path.", "filepath", {})
    mesh = obj.data
    count = len(mesh.vertices)
    borrowed: list[tuple[str, np.ndarray | None]] = []
    try:
        exported = []
        for name in names:
            export_name = export_attribute_name(name)
            values = store.weights[name]
            if values.shape != (count,):
                _fail(f"Mask {name!r} does not match the vertex count.", name, {})
            saved = _borrow_export_attribute(mesh, export_name, values)
            borrowed.append((export_name, saved))
            exported.append(export_name)
        if borrowed:
            mesh.update()
        from ..export import export_asset

        extension = os.path.splitext(filepath)[1].lower()
        options = {"export_attributes": True} if extension in _GLTF_EXTENSIONS else None
        report = export_asset(
            filepath,
            targets=[obj.name],
            qa_enabled=False,
            auto_uv=False,
            options=options,
        )
    finally:
        for export_name, saved in reversed(borrowed):
            _restore_export_attribute(mesh, export_name, saved)
        if borrowed:
            mesh.update()
    return {
        "filepath": report.get("filepath", filepath),
        "format": report.get("format"),
        "attributes": exported,
    }


def mask(object: str, action: str, **keys):
    """Run one ``blinder_sculpt_mask`` action. Returns masks and face sets, or ``{ok: false, error}``."""
    from .measure import _lookup
    from .renders import execute_renders, parse_renders

    try:
        raw_renders = keys.pop("renders", None)
        if not isinstance(action, str) or action not in ACTIONS:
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
        renders = parse_renders(raw_renders)
        obj = _lookup(object, "object")

        def _attach(payload: dict) -> dict:
            if renders is not None:
                payload["renders"] = execute_renders(obj, renders)
            return payload

        if action == "face_sets":
            _assign_face_sets(obj)
            return _attach(_response(obj, _read_store(obj.data)))
        if action == "list":
            store = _read_store(obj.data)
            return _attach({"ok": True, "object": obj.name, "masks": list(store.order)})
        if action == "inspect":
            store = _read_store(obj.data)
            if "name" in keys:
                name = validate_mask_name(keys["name"], "name")
                _require_known(store, [name], "name")
                store = MaskStore(order=[name], weights={name: store.weights[name]})
            return _attach(_response(obj, store))
        if action == "export":
            store = _read_store(obj.data)
            names = _export_names(store, keys)
            exported = _export_masks(obj, store, names, keys.get("filepath"))
            return _attach(_response(obj, _read_store(obj.data), {"export": exported}))
        store = _read_store(obj.data)
        if action == "create":
            _apply_create(obj, store, keys)
        elif action == "combine":
            _apply_combine(store, keys)
        elif action == "edit":
            _apply_edit(obj, store, keys)
        elif action == "delete":
            _apply_delete(store, keys)
        else:
            _fail(f"Unknown action {action!r}. Valid actions: {list(ACTIONS)}.", "action", {"valid": list(ACTIONS)})
        _write_store(obj, store)
        return _attach(_response(obj, store))
    except InputError as exc:
        return exc.as_dict()
