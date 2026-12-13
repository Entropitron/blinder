# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Parameter edits for existing glTF cameras and KHR_lights_punctual lights.

Merges the requested fields, then checks the stored object. Does not create
cameras or lights, change their type, or drop unrelated properties.
"""

import math

from .scene_ir_schema import validate_instance

EXTENSION = "KHR_lights_punctual"
_HALF_PI = math.pi / 2
_DEFAULT_OUTER = math.pi / 4  # Spec default when outerConeAngle is omitted.
_POSITIVE = {"type": "number", "exclusiveMinimum": 0}
_NONNEGATIVE = {"type": "number", "minimum": 0}
_UNIT = {"type": "number", "minimum": 0, "maximum": 1}
PERSPECTIVE = {
    "type": "object", "additionalProperties": False,
    "description": "Fields to merge into an existing perspective camera. zfar and aspectRatio may stay omitted.",
    "properties": {"aspectRatio": _POSITIVE, "yfov": _POSITIVE, "zfar": _POSITIVE, "znear": _POSITIVE},
}
ORTHOGRAPHIC = {
    "type": "object", "additionalProperties": False,
    "description": "Fields to merge into an existing orthographic camera. znear may be zero; magnification may not.",
    "properties": {
        "xmag": {"type": "number"}, "ymag": {"type": "number"},
        "zfar": _POSITIVE, "znear": _NONNEGATIVE,
    },
}
CAMERA = {
    "type": "object", "additionalProperties": False, "required": ["index"],
    "description": "One existing camera, addressed by index. Supply the projection that matches its type.",
    "properties": {"index": {"type": "integer", "minimum": 0},
                   "perspective": PERSPECTIVE, "orthographic": ORTHOGRAPHIC},
}
SPOT = {
    "type": "object", "additionalProperties": False,
    "description": "Spot cone angles in radians. innerConeAngle must stay below outerConeAngle.",
    "properties": {"innerConeAngle": _NONNEGATIVE, "outerConeAngle": {**_NONNEGATIVE, "maximum": _HALF_PI}},
}
LIGHT = {
    "type": "object", "additionalProperties": False, "required": ["index"],
    "description": "One existing KHR_lights_punctual light, addressed by index. color is linear RGB in [0,1]. "
                   "range applies to point and spot lights. Spot lights keep a spot object.",
    "properties": {
        "index": {"type": "integer", "minimum": 0},
        "color": {"type": "array", "minItems": 3, "maxItems": 3, "items": _UNIT},
        "intensity": _NONNEGATIVE, "range": _POSITIVE, "spot": SPOT,
    },
}


def punctual_lights(document):
    """Return the punctual light array, or an empty list when the extension is absent."""
    extensions = document.get("extensions")
    if not isinstance(extensions, dict) or EXTENSION not in extensions:
        return []
    block = extensions[EXTENSION]
    if not isinstance(block, dict):
        raise ValueError("KHR_lights_punctual must be an object")
    if "lights" not in block:
        return []
    lights = block["lights"]
    if not isinstance(lights, list):
        raise ValueError("KHR_lights_punctual lights must be an array")
    return lights


def _number(value, label):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    return value


def _validate_projection(kind, merged):
    if kind == "perspective":
        for key in ("yfov", "znear"):
            if key not in merged:
                raise ValueError(f"Perspective camera requires {key}")
        if _number(merged["yfov"], "yfov") <= 0 or _number(merged["znear"], "znear") <= 0:
            raise ValueError("Perspective yfov and znear must be greater than zero")
        if "aspectRatio" in merged and _number(merged["aspectRatio"], "aspectRatio") <= 0:
            raise ValueError("aspectRatio must be greater than zero")
        if "zfar" in merged and _number(merged["zfar"], "zfar") <= merged["znear"]:
            raise ValueError("zfar must be greater than znear")
        return
    for key in ("xmag", "ymag", "zfar", "znear"):
        if key not in merged:
            raise ValueError(f"Orthographic camera requires {key}")
    if _number(merged["xmag"], "xmag") == 0 or _number(merged["ymag"], "ymag") == 0:
        raise ValueError("Orthographic magnification must not be zero")
    znear = _number(merged["znear"], "znear")
    if znear < 0 or _number(merged["zfar"], "zfar") <= znear:
        raise ValueError("Orthographic zfar must be greater than znear")


def apply_camera(document, change, record):
    """Merge one projection into an existing camera and record the JSON pointers written."""
    validate_instance(change, CAMERA)
    index = change["index"]
    cameras = document.get("cameras")
    if (not isinstance(cameras, list) or type(index) is not int or not 0 <= index < len(cameras)
            or not isinstance(cameras[index], dict)):
        raise ValueError(f"Missing camera {index}")
    chosen = [key for key in ("perspective", "orthographic") if key in change]
    if not chosen:
        raise ValueError("Specify one perspective or orthographic parameter object")
    if len(chosen) > 1:
        raise ValueError("Specify only one projection")
    kind = chosen[0]
    patch = change[kind]
    if not patch:
        raise ValueError("Supply at least one camera parameter")
    camera = cameras[index]
    if camera.get("type") != kind:
        raise ValueError(f"Camera {index} is {camera.get('type')!r}; cannot merge {kind} parameters")
    other = "orthographic" if kind == "perspective" else "perspective"
    if other in camera:
        raise ValueError("Camera defines both projections")
    current = camera.get(kind, {})
    if not isinstance(current, dict):
        raise ValueError(f"Camera {kind} parameters must be an object")
    merged = {**current, **patch}
    _validate_projection(kind, merged)
    for field in patch:
        record(f"/cameras/{index}/{kind}/{field}")
    camera[kind] = merged


def _validate_light(light):
    kind = light.get("type")
    if kind not in ("directional", "point", "spot"):
        raise ValueError(f"Unsupported light type: {kind!r}")
    if "color" in light:
        color = light["color"]
        if (not isinstance(color, list) or len(color) != 3
                or any(type(channel) not in (int, float) or not math.isfinite(channel) or not 0 <= channel <= 1
                       for channel in color)):
            raise ValueError("Light color must be three components in [0,1]")
    if "intensity" in light and _number(light["intensity"], "intensity") < 0:
        raise ValueError("Light intensity must be nonnegative")
    if "range" in light:
        if kind == "directional":
            raise ValueError("Directional lights cannot define range")
        if _number(light["range"], "range") <= 0:
            raise ValueError("Light range must be greater than zero")
    if kind != "spot" and "spot" in light:
        raise ValueError(f"{kind} lights cannot define spot angles")
    if kind == "spot":
        spot = light.get("spot")
        if not isinstance(spot, dict):
            raise ValueError("Spot lights require a spot object")
        inner = _number(spot.get("innerConeAngle", 0), "innerConeAngle")
        outer = _number(spot.get("outerConeAngle", _DEFAULT_OUTER), "outerConeAngle")
        if inner < 0 or outer < 0 or outer > _HALF_PI or inner >= outer:
            raise ValueError("innerConeAngle must be less than outerConeAngle, with outerConeAngle in [0, pi/2]")


def apply_light(document, change, record):
    """Merge punctual parameters into an existing light and record the JSON pointers written."""
    validate_instance(change, LIGHT)
    index = change["index"]
    lights = punctual_lights(document)
    if type(index) is not int or not 0 <= index < len(lights) or not isinstance(lights[index], dict):
        raise ValueError(f"Missing light {index}")
    fields = [key for key in ("color", "intensity", "range", "spot") if key in change]
    if not fields:
        raise ValueError(f"Missing changes to lights[{index}]")
    light = lights[index]
    merged = dict(light)
    for key in fields:
        if key != "spot":
            merged[key] = change[key]
            continue
        if not change["spot"]:
            raise ValueError("Supply at least one spot angle")
        current = light.get("spot", {})
        if not isinstance(current, dict):
            raise ValueError("Spot angles must be an object")
        merged["spot"] = {**current, **change["spot"]}
    _validate_light(merged)
    base = f"/extensions/{EXTENSION}/lights/{index}"
    for key in fields:
        if key == "spot":
            for angle in change["spot"]:
                record(f"{base}/spot/{angle}")
        else:
            record(f"{base}/{key}")
    for key in fields:
        light[key] = merged[key]
