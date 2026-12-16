# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Optional ``renders`` for ``blinder_sculpt`` and ``blinder_sculpt_mask``.

Each item is ``{mode, path, w, h}`` plus optional ``camera``,
``attribute_palette`` (default ``gray``), and ``attribute_range``. The modes
are accepted only inside this list. They are not ``RENDER_MODES``.

``heatmap_disp`` writes a temporary float point attribute of displacement
length in metres, renders it with ``render_view(..., mode="attribute")``,
and deletes that attribute before returning. ``mask:<name>`` renders the
existing float mask ``.sculpt_mask_<name>`` the same way, without copying it
into a colour attribute. When ``attribute_range`` is omitted, the attribute
render stretches that mask's own min and max across the palette, so a peak
of 0.35 still reaches white. An explicit range keeps absolute weights.
Positions are unchanged.
"""

from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass

import numpy as np

from .layers import BASE_ATTR, PROP, attribute_name as layer_attribute_name
from .regions import InputError

HEATMAP_ATTR = ".sculpt_heatmap_disp"
MODES = ("heatmap_disp", "mask:<name>")
PALETTES = ("gray", "turbo", "diverging")
ITEM_KEYS = ("mode", "path", "w", "h", "camera", "attribute_palette", "attribute_range")
_DIAGNOSTIC_PREFIX = "__blinder_diag_"
_ATTR_IO = {
    "FLOAT": ("value", np.float32, 1),
    "INT": ("value", np.int32, 1),
    "INT8": ("value", np.int8, 1),
    "BOOLEAN": ("value", np.bool_, 1),
    "FLOAT_VECTOR": ("vector", np.float32, 3),
    "FLOAT_COLOR": ("color", np.float32, 4),
    "BYTE_COLOR": ("color", np.float32, 4),
}


@dataclass(frozen=True)
class RenderRequest:
    index: int
    mode: str
    path: str
    w: int
    h: int
    camera: str | None
    palette: str
    value_range: tuple[float, float] | None
    mask_name: str | None


def _fail(message: str, path: str, details: dict | None = None) -> None:
    raise InputError("INVALID_PARAM", message, path, details or {})


def _positive_int(value, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        _fail(f"{path} must be an integer >= 1.", path, {})
    return value


def _finite_pair(value, path: str) -> tuple[float, float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, list) or len(value) != 2:
        _fail(f"{path} must be [min, max].", path, {})
    low, high = value
    if (
        isinstance(low, bool)
        or isinstance(high, bool)
        or not isinstance(low, (int, float))
        or not isinstance(high, (int, float))
    ):
        _fail(f"{path} must be two finite numbers with min < max.", path, {})
    low_f, high_f = float(low), float(high)
    if not np.isfinite(low_f) or not np.isfinite(high_f) or not low_f < high_f:
        _fail(f"{path} must be two finite numbers with min < max.", path, {})
    return (low_f, high_f)


def _palette(value, path: str) -> str:
    if not isinstance(value, str):
        _fail(
            f"Unknown attribute_palette {value!r}. Valid palettes: {list(PALETTES)}.",
            path,
            {"valid": list(PALETTES)},
        )
    palette = value.strip().lower()
    if palette not in PALETTES:
        _fail(
            f"Unknown attribute_palette {value!r}. Valid palettes: {list(PALETTES)}.",
            path,
            {"valid": list(PALETTES)},
        )
    return palette


def _parse_mode(mode: str, path: str) -> tuple[str, str | None]:
    if mode == "heatmap_disp":
        return "heatmap", None
    if mode.startswith("mask:"):
        from .fields import validate_mask_name

        return "mask", validate_mask_name(mode[len("mask:") :], path)
    _fail(
        f"Unknown render mode {mode!r}. Valid modes: {list(MODES)}.",
        path,
        {"valid": list(MODES)},
    )


def parse_renders(value) -> list[RenderRequest] | None:
    """Parse ``renders``. ``None`` means the caller omitted it."""
    if value is None:
        return None
    if not isinstance(value, list) or not value:
        _fail(
            "renders must be a non-empty list.",
            "renders",
            {"valid_modes": list(MODES), "valid_keys": list(ITEM_KEYS)},
        )
    requests = []
    for index, item in enumerate(value):
        path = f"renders[{index}]"
        if not isinstance(item, dict):
            _fail(f"{path} must be an object.", path, {"valid_keys": list(ITEM_KEYS)})
        unknown = sorted(set(item) - set(ITEM_KEYS))
        if unknown:
            _fail(
                f"Unknown key {unknown[0]!r}. Valid keys: {list(ITEM_KEYS)}.",
                f"{path}.{unknown[0]}",
                {"valid_keys": list(ITEM_KEYS), "unknown": unknown},
            )
        if "mode" not in item or "path" not in item or "w" not in item or "h" not in item:
            _fail(
                f"{path} requires mode, path, w, and h.",
                path,
                {"required": ["mode", "path", "w", "h"]},
            )
        mode = item["mode"]
        if not isinstance(mode, str) or not mode.strip():
            _fail(f"{path}.mode must be a non-empty string.", f"{path}.mode", {"valid": list(MODES)})
        mode = mode.strip()
        _kind, mask_name = _parse_mode(mode, f"{path}.mode")
        filepath = item["path"]
        if not isinstance(filepath, str) or not filepath:
            _fail(f"{path}.path must be a non-empty string.", f"{path}.path", {})
        camera = None
        if "camera" in item:
            camera = item["camera"]
            if not isinstance(camera, str) or not camera:
                _fail(f"{path}.camera must be a non-empty camera name.", f"{path}.camera", {})
        palette = "gray"
        if "attribute_palette" in item:
            palette = _palette(item["attribute_palette"], f"{path}.attribute_palette")
        value_range = None
        if "attribute_range" in item:
            value_range = _finite_pair(item["attribute_range"], f"{path}.attribute_range")
        requests.append(
            RenderRequest(
                index=index,
                mode=mode,
                path=filepath,
                w=_positive_int(item["w"], f"{path}.w"),
                h=_positive_int(item["h"], f"{path}.h"),
                camera=camera,
                palette=palette,
                value_range=value_range,
                mask_name=mask_name,
            )
        )
    return requests


def check_renders(obj, requests: list[RenderRequest]) -> None:
    """Reject a ``mask:<name>`` whose mask is not stored. Heatmaps are not checked."""
    needed = [item for item in requests if item.mask_name is not None]
    if not needed:
        return
    from .fields import _read_store

    store = _read_store(obj.data)
    names = list(store.order)
    for item in needed:
        if item.mask_name not in store.order:
            _fail(
                f"Unknown mask {item.mask_name!r}. Masks: {names}.",
                f"renders[{item.index}].mode",
                {"masks": names},
            )


def _read_co(mesh) -> np.ndarray:
    count = len(mesh.vertices)
    coords = np.empty((count, 3), dtype=np.float32)
    if count:
        mesh.vertices.foreach_get("co", coords.ravel())
    return coords


def _read_vectors(mesh, name: str, count: int) -> np.ndarray:
    attr = mesh.attributes.get(name)
    if attr is None or str(attr.data_type) != "FLOAT_VECTOR" or str(attr.domain) != "POINT" or len(attr.data) != count:
        _fail(
            f"{name} must be a float vector point attribute of length {count}.",
            name,
            {"attribute": name},
        )
    data = np.empty((count, 3), dtype=np.float32)
    if count:
        attr.data.foreach_get("vector", data.ravel())
    return data


def _enabled_layer_lengths(mesh, count: int) -> np.ndarray | None:
    """Length of the sum of enabled layer vectors times strength. ``None`` when there is no layer store."""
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
    order = meta.get("order")
    stored = meta.get("layers")
    if not isinstance(order, list) or not isinstance(stored, dict):
        _fail("blinder_sculpt_layers must list layers.", PROP, {})
    total = np.zeros((count, 3), dtype=np.float64)
    for name in order:
        if not isinstance(name, str):
            _fail("blinder_sculpt_layers order must be a list of layer names.", PROP, {})
        info = stored.get(name, {})
        if not isinstance(info, dict):
            _fail(f"Layer {name!r} metadata must be an object.", f"{PROP}.{name}", {})
        enabled = info.get("enabled", True)
        strength = info.get("strength", 1.0)
        if not isinstance(enabled, bool):
            _fail(f"Layer {name!r} enabled must be a boolean.", f"{PROP}.{name}.enabled", {})
        if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not np.isfinite(float(strength)):
            _fail(f"Layer {name!r} strength must be a finite number.", f"{PROP}.{name}.strength", {})
        if not enabled or float(strength) == 0.0:
            continue
        vectors = _read_vectors(mesh, layer_attribute_name(name), count)
        total += float(strength) * vectors.astype(np.float64)
    return np.linalg.norm(total, axis=1)


def displacement_lengths(mesh) -> np.ndarray:
    """Displacement length in metres. Base distance wins; otherwise enabled layers; otherwise 0."""
    count = len(mesh.vertices)
    if mesh.attributes.get(BASE_ATTR) is not None:
        positions = _read_co(mesh).astype(np.float64)
        base = _read_vectors(mesh, BASE_ATTR, count).astype(np.float64)
        return np.linalg.norm(positions - base, axis=1)
    layered = _enabled_layer_lengths(mesh, count)
    if layered is not None:
        return layered
    return np.zeros((count,), dtype=np.float64)


def _capture(mesh, name: str):
    attr = mesh.attributes.get(name)
    if attr is None:
        return None
    data_type = str(attr.data_type)
    spec = _ATTR_IO.get(data_type)
    if spec is None:
        _fail(
            f"Cannot replace attribute {name!r} of type {data_type!r} for the heatmap.",
            name,
            {"attribute": name, "data_type": data_type},
        )
    prop, dtype, width = spec
    count = len(attr.data)
    values = np.empty(count * width, dtype=dtype)
    if count:
        attr.data.foreach_get(prop, values)
    return (data_type, str(attr.domain), values, prop)


def _restore(mesh, name: str, saved) -> None:
    attr = mesh.attributes.get(name)
    if attr is not None:
        mesh.attributes.remove(attr)
    if saved is None:
        return
    data_type, domain, values, prop = saved
    restored = mesh.attributes.new(name=name, type=data_type, domain=domain)
    if len(values):
        restored.data.foreach_set(prop, np.ascontiguousarray(values))


def _write_float(mesh, name: str, values: np.ndarray) -> None:
    attr = mesh.attributes.get(name)
    if attr is not None:
        mesh.attributes.remove(attr)
    attr = mesh.attributes.new(name=name, type="FLOAT", domain="POINT")
    if len(values):
        attr.data.foreach_set("value", np.ascontiguousarray(values, dtype=np.float32).ravel())


def _restore_co(mesh, positions: np.ndarray) -> None:
    current = _read_co(mesh)
    if current.shape != positions.shape or not np.array_equal(current, positions):
        mesh.vertices.foreach_set("co", np.ascontiguousarray(positions, dtype=np.float32).ravel())
        mesh.update()


@contextlib.contextmanager
def _render_scene(obj):
    """Hide other meshes, tighten the pixel filter, and drop a leftover diagnostic material."""
    import blinder

    view_layer = blinder.context.view_layer
    scene = blinder.context.scene
    previous_override = view_layer.material_override if view_layer is not None else None
    previous_filter = scene.render.filter_size if scene is not None else None
    hidden: list[str] = []
    unhide_self = False
    try:
        if scene is not None and previous_filter is not None:
            scene.render.filter_size = 0.01
        for other in list(blinder.data.objects):
            if getattr(other, "type", None) != "MESH" or other.name == obj.name:
                continue
            if not other.hide_render:
                other.hide_render = True
                hidden.append(other.name)
        if obj.hide_render:
            obj.hide_render = False
            unhide_self = True
        yield
    finally:
        if unhide_self:
            try:
                obj.hide_render = True
            except ReferenceError:
                pass
        for name in hidden:
            other = blinder.data.objects.get(name)
            if other is None:
                continue
            try:
                other.hide_render = False
            except ReferenceError:
                pass
        if scene is not None and previous_filter is not None:
            try:
                scene.render.filter_size = previous_filter
            except ReferenceError:
                pass
        if view_layer is not None:
            try:
                current = view_layer.material_override
                if current is not None and str(current.name).startswith(_DIAGNOSTIC_PREFIX):
                    view_layer.material_override = previous_override
            except ReferenceError:
                pass
        for mat in list(blinder.data.materials):
            try:
                if str(mat.name).startswith(_DIAGNOSTIC_PREFIX) and mat.users == 0:
                    blinder.data.materials.remove(mat)
            except ReferenceError:
                pass


def _invoke_render(obj, item: RenderRequest, attribute: str, value_range: tuple[float, float] | None) -> dict:
    from ..render import render_view

    with _render_scene(obj):
        return render_view(
            item.path,
            targets=[obj.name],
            view="top",
            resolution=(item.w, item.h),
            samples=1,
            transparent=True,
            auto_light=False,
            device="CPU",
            use_denoising=False,
            mode="attribute",
            camera=item.camera,
            attribute=attribute,
            attribute_range=value_range,
            attribute_palette=item.palette,
        )


def _entry(item: RenderRequest, report: dict) -> dict:
    view = report["view"]
    entry = {
        "mode": item.mode,
        "path": view["filepath"],
        "w": int(item.w),
        "h": int(item.h),
    }
    if item.camera is not None:
        entry["camera"] = item.camera
    return entry


def _render_one(obj, item: RenderRequest) -> dict:
    mesh = obj.data
    positions = _read_co(mesh)
    saved = None
    wrote_heatmap = False
    try:
        if item.mask_name is None:
            lengths = displacement_lengths(mesh).astype(np.float32)
            saved = _capture(mesh, HEATMAP_ATTR)
            wrote_heatmap = True
            _write_float(mesh, HEATMAP_ATTR, lengths)
            mesh.update()
            attribute = HEATMAP_ATTR
        else:
            from .fields import attribute_name

            attribute = attribute_name(item.mask_name)
        try:
            report = _invoke_render(obj, item, attribute, item.value_range)
        except InputError:
            raise
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
            _fail(str(exc), f"renders[{item.index}]", {})
        return _entry(item, report)
    finally:
        if wrote_heatmap:
            _restore(mesh, HEATMAP_ATTR, saved)
            mesh.update()
        _restore_co(mesh, positions)


def execute_renders(obj, requests: list[RenderRequest]) -> list[dict]:
    """Render each item. The temporary heatmap attribute is gone afterwards."""
    check_renders(obj, requests)
    return [_render_one(obj, item) for item in requests]
