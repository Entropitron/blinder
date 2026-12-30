# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Metaball objects, element kernels, and element animation."""

from __future__ import annotations

from typing import Any

KERNELS = ("DEFAULT", "BLINN", "WYVILL", "LINKS", "HART")
ELEMENT_TYPES = ("BALL", "CAPSULE", "PLANE", "ELLIPSOID", "CUBE")


def _kernel(value: Any, *, element: bool) -> str:
    if value is None:
        return "DEFAULT"
    name = str(value).upper()
    if name not in KERNELS:
        where = "element" if element else "metaball"
        raise ValueError(f"{where} kernel must be one of {list(KERNELS)}, got {value!r}")
    return name


def _vec(value: Any, count: int, name: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != count:
        raise ValueError(f"{name} must be {count} numbers")
    out = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError(f"{name} must be {count} numbers")
        out.append(float(item))
    return out


def normalize_element(raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise TypeError(f"elements[{index}] must be an object")
    kind = str(raw.get("type") or "BALL").upper()
    if kind == "TUBE":
        kind = "CAPSULE"
    if kind not in ELEMENT_TYPES:
        raise ValueError(f"elements[{index}].type must be one of {list(ELEMENT_TYPES)}")
    element: dict[str, Any] = {
        "type": kind,
        "co": _vec(raw.get("co", (0.0, 0.0, 0.0)), 3, f"elements[{index}].co"),
        "radius": float(raw.get("radius", 2.0)),
        "stiffness": float(raw.get("stiffness", 2.0)),
        "negative": bool(raw.get("negative", False)),
        "hide": bool(raw.get("hide", False)),
        "kernel": _kernel(raw.get("kernel"), element=True),
    }
    if element["radius"] <= 0.0:
        raise ValueError(f"elements[{index}].radius must be positive")
    if "size" in raw and raw["size"] is not None:
        element["size"] = _vec(raw["size"], 3, f"elements[{index}].size")
    if "rotation" in raw and raw["rotation"] is not None:
        element["rotation"] = _vec(raw["rotation"], 4, f"elements[{index}].rotation")
    keys = raw.get("keys")
    if keys is not None:
        if not isinstance(keys, list) or not keys:
            raise ValueError(f"elements[{index}].keys must be a non-empty list")
        cooked = []
        for key_index, key in enumerate(keys):
            if not isinstance(key, dict) or "frame" not in key:
                raise ValueError(f"elements[{index}].keys[{key_index}] needs a frame")
            item: dict[str, Any] = {"frame": float(key["frame"])}
            if "co" in key:
                item["co"] = _vec(key["co"], 3, f"elements[{index}].keys[{key_index}].co")
            if "radius" in key:
                item["radius"] = float(key["radius"])
            if "co" not in item and "radius" not in item:
                raise ValueError(f"elements[{index}].keys[{key_index}] needs co or radius")
            cooked.append(item)
        element["keys"] = cooked
    return element


def normalize_params(params: dict[str, Any] | None) -> dict[str, Any]:
    raw = dict(params or {})
    elements = raw.get("elements")
    if elements is None:
        elements = [{"type": "BALL"}]
    if not isinstance(elements, list) or not elements:
        raise ValueError("metaball params.elements must be a non-empty list")
    out: dict[str, Any] = {
        "threshold": float(raw.get("threshold", 0.6)),
        "resolution": float(raw.get("resolution", 0.4)),
        "render_resolution": float(raw.get("render_resolution", raw.get("resolution", 0.2))),
        "kernel": _kernel(raw.get("kernel"), element=False),
        "elements": [normalize_element(item, index) for index, item in enumerate(elements)],
    }
    return out


def _apply_element(element, spec: dict[str, Any]) -> None:
    element.type = spec["type"]
    element.co = spec["co"]
    element.radius = spec["radius"]
    element.stiffness = spec["stiffness"]
    element.use_negative = spec["negative"]
    element.hide = spec["hide"]
    element.kernel = spec["kernel"]
    if "size" in spec:
        element.size_x, element.size_y, element.size_z = spec["size"]
    if "rotation" in spec:
        element.rotation = spec["rotation"]
    for key in spec.get("keys") or ():
        frame = key["frame"]
        if "co" in key:
            element.co = key["co"]
            element.keyframe_insert("co", frame=frame)
        if "radius" in key:
            element.radius = key["radius"]
            element.keyframe_insert("radius", frame=frame)


def create(
    name: str,
    *,
    elements: list[dict[str, Any]] | None = None,
    threshold: float = 0.6,
    resolution: float = 0.4,
    render_resolution: float | None = None,
    kernel: str = "DEFAULT",
    location=(0.0, 0.0, 0.0),
    rotation=(0.0, 0.0, 0.0),
    scale=(1.0, 1.0, 1.0),
    collection: str | None = None,
) -> Any:
    import blinder

    from . import api

    params = normalize_params(
        {
            "elements": elements,
            "threshold": threshold,
            "resolution": resolution,
            "render_resolution": resolution if render_resolution is None else render_resolution,
            "kernel": kernel,
        }
    )
    mb = blinder.data.metaballs.new(name)
    mb.threshold = params["threshold"]
    mb.resolution = params["resolution"]
    mb.render_resolution = params["render_resolution"]
    mb.kernel = params["kernel"]
    for spec in params["elements"]:
        _apply_element(mb.elements.new(type=spec["type"]), spec)
    obj = blinder.data.objects.new(name, mb)
    api._apply_initial_transform(obj, location, rotation, scale)
    api._resolve_collection(collection).objects.link(obj)
    return obj


def extract_params(obj) -> dict[str, Any]:
    from . import animation

    mb = obj.data
    curves = animation._action_fcurves(mb)
    keyed: dict[int, dict[float, dict[str, Any]]] = {}
    for curve in curves:
        path = curve.data_path
        if not path.startswith("elements[") or "]." not in path:
            continue
        index_text, attr = path[len("elements[") :].split("].", 1)
        try:
            index = int(index_text)
        except ValueError:
            continue
        if attr not in {"co", "radius"}:
            continue
        for point in curve.keyframe_points:
            frame = float(point.co[0])
            slot = keyed.setdefault(index, {}).setdefault(frame, {"frame": frame})
            if attr == "radius":
                slot["radius"] = float(point.co[1])
            else:
                co = slot.setdefault("co", [0.0, 0.0, 0.0])
                co[int(curve.array_index)] = float(point.co[1])

    elements = []
    for index, element in enumerate(mb.elements):
        item: dict[str, Any] = {
            "type": str(element.type),
            "co": [round(float(v), 6) for v in element.co],
            "radius": round(float(element.radius), 6),
            "stiffness": round(float(element.stiffness), 6),
            "size": [
                round(float(element.size_x), 6),
                round(float(element.size_y), 6),
                round(float(element.size_z), 6),
            ],
            "rotation": [round(float(v), 6) for v in element.rotation],
            "negative": bool(element.use_negative),
            "hide": bool(element.hide),
            "kernel": str(element.kernel),
        }
        frames = keyed.get(index)
        if frames:
            keys = []
            for frame in sorted(frames):
                key = {"frame": frames[frame]["frame"]}
                if "co" in frames[frame]:
                    key["co"] = [round(float(v), 6) for v in frames[frame]["co"]]
                if "radius" in frames[frame]:
                    key["radius"] = round(float(frames[frame]["radius"]), 6)
                keys.append(key)
            item["keys"] = keys
        elements.append(item)
    return {
        "threshold": round(float(mb.threshold), 6),
        "resolution": round(float(mb.resolution), 6),
        "render_resolution": round(float(mb.render_resolution), 6),
        "kernel": str(mb.kernel),
        "elements": elements,
    }


def build(
    name: str,
    elements: list[dict[str, Any]] | None = None,
    threshold: float = 0.6,
    resolution: float = 0.4,
    kernel: str = "DEFAULT",
    location: list[float] | None = None,
) -> dict[str, Any]:
    """Create or replace a metaball. MCP entry point."""
    import blinder

    existing = blinder.data.objects.get(name)
    if existing is not None:
        data = existing.data
        blinder.data.objects.remove(existing, do_unlink=True)
        if data is not None and getattr(data, "users", 1) == 0 and hasattr(blinder.data, "metaballs"):
            if data.name in blinder.data.metaballs:
                blinder.data.metaballs.remove(data)
    obj = create(
        name,
        elements=elements,
        threshold=threshold,
        resolution=resolution,
        kernel=kernel,
        location=tuple(location) if location is not None else (0.0, 0.0, 0.0),
    )
    return {"name": obj.name, "elements": len(obj.data.elements), "kernel": str(obj.data.kernel)}
