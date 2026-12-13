# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""NPR style profiles: a Godot 4 cel shader and a matching unlit glTF ramp.

``generate_style`` writes a runtime Godot 4 spatial shader (toon bands, rim,
and a stylized highlight) plus the ramp texture that shader samples. The same
ramp is embedded in a glTF 2.0 material using ``KHR_materials_unlit``, so a
viewer that cannot run the shader still shows the authored diffuse colors.

Colors are 8-bit sRGB. The same arguments always write the same bytes. The
unlit material is the diffuse ramp only: rim light and the specular spark
depend on the view and stay in the Godot shader.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import zlib
from typing import Any, Mapping, Sequence

SCHEMA_VERSION = "1.0"

# Inclusive bounds. ``size`` must also be at least twice ``bands`` so every
# cel band owns a texel and a stable center sample.
LIMITS: dict[str, Any] = {
    "bands": [2, 8],
    "size": [8, 256],
    "size_per_band": 2,
    "palette_stops": [2, 8],
    "rim": [0.0, 1.0],
    "rim_power": [0.5, 8.0],
    "highlight": [0.0, 1.0],
    "highlight_size": [0.02, 1.0],
    "wrap": [0.0, 1.0],
    "painterly": [0.0, 1.0],
    "roughness": [0.0, 1.0],
    "seed": [0, 2147483647],
    "name_length": [1, 64],
}

SHADER_UNIFORMS: tuple[str, ...] = (
    "albedo_color",
    "cel_ramp",
    "ramp_size",
    "bands",
    "wrap",
    "painterly_amount",
    "rim_strength",
    "rim_power",
    "rim_color",
    "highlight_strength",
    "highlight_size",
    "highlight_color",
    "roughness_amount",
)

# Shadow to light, as sRGB bytes. These are the painterly source stops.
PALETTES: dict[str, tuple[tuple[int, int, int], ...]] = {
    "anime": ((28, 36, 64), (70, 110, 168), (232, 214, 186), (255, 248, 236)),
    "gouache": ((48, 42, 38), (92, 74, 58), (176, 132, 96), (214, 186, 150), (242, 230, 210)),
    "oil": ((42, 28, 36), (112, 48, 52), (176, 96, 64), (214, 164, 92), (236, 214, 176)),
    "watercolor": ((36, 58, 72), (72, 112, 128), (142, 176, 176), (206, 220, 214), (240, 244, 238)),
    "ink_wash": ((18, 16, 16), (72, 68, 64), (168, 160, 148), (236, 230, 218)),
    "fresco": ((62, 48, 40), (128, 92, 68), (186, 154, 118), (224, 206, 176), (244, 236, 220)),
    "moss": ((24, 32, 22), (48, 72, 42), (92, 122, 64), (168, 186, 112), (226, 230, 196)),
    "sunset": ((42, 24, 48), (128, 48, 64), (204, 96, 64), (236, 168, 96), (252, 224, 186)),
}

STYLE_PROFILES: dict[str, dict[str, Any]] = {
    "cel": {
        "description": "Hard cel bands, a cool rim, and a tight specular spark.",
        "bands": 3,
        "rim": 0.28,
        "rim_power": 4.0,
        "highlight": 0.55,
        "highlight_size": 0.08,
        "wrap": 0.0,
        "painterly": 0.0,
        "roughness": 0.55,
        "palette": "anime",
    },
    "toon": {
        "description": "Wrapped toon steps with a softer highlight and a warm gouache palette.",
        "bands": 4,
        "rim": 0.22,
        "rim_power": 2.5,
        "highlight": 0.4,
        "highlight_size": 0.22,
        "wrap": 0.25,
        "painterly": 0.0,
        "roughness": 0.42,
        "palette": "gouache",
    },
    "painterly": {
        "description": "Brushy ramp variation, a broad highlight, and an oil-paint palette.",
        "bands": 5,
        "rim": 0.18,
        "rim_power": 2.0,
        "highlight": 0.35,
        "highlight_size": 0.35,
        "wrap": 0.12,
        "painterly": 0.45,
        "roughness": 0.72,
        "palette": "oil",
    },
    "ink": {
        "description": "Two-tone ink wash with a strong rim and a very small spark.",
        "bands": 2,
        "rim": 0.7,
        "rim_power": 5.0,
        "highlight": 0.12,
        "highlight_size": 0.05,
        "wrap": 0.0,
        "painterly": 0.0,
        "roughness": 0.86,
        "palette": "ink_wash",
    },
}

_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_Color = tuple[int, int, int]


class StyleSchemaError(ValueError):
    """A style document does not match the published style schema."""


def list_style_profiles() -> list[str]:
    """Return NPR profile names in authored order."""
    return list(STYLE_PROFILES)


def list_palettes() -> list[str]:
    """Return painterly palette names in authored order."""
    return list(PALETTES)


def _build_schema() -> dict[str, Any]:
    color = {
        "type": "array",
        "minItems": 3,
        "maxItems": 3,
        "items": {"type": "number", "minimum": 0, "maximum": 1},
    }
    byte = {"type": "integer", "minimum": 0, "maximum": 255}
    byte_color = {"type": "array", "minItems": 3, "maxItems": 3, "items": byte}
    unit = {"type": "number", "minimum": 0, "maximum": 1}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "blinder.style.schema.1.0",
        "type": "object",
        "additionalProperties": False,
        "required": [
            "schema_version",
            "name",
            "profile",
            "description",
            "palette_name",
            "seed",
            "size",
            "parameters",
            "palette",
            "bands_u8",
            "ramp_u8",
            "files",
            "digests",
            "gltf",
            "shader",
        ],
        "properties": {
            "schema_version": {"type": "string", "const": SCHEMA_VERSION},
            "name": {"type": "string", "pattern": _NAME_RE.pattern},
            "profile": {"type": "string", "enum": list(STYLE_PROFILES)},
            "description": {"type": "string", "minLength": 1},
            "palette_name": {"type": ["string", "null"], "enum": [*PALETTES.keys(), None]},
            "seed": {"type": "integer", "minimum": LIMITS["seed"][0], "maximum": LIMITS["seed"][1]},
            "size": {"type": "integer", "minimum": LIMITS["size"][0], "maximum": LIMITS["size"][1]},
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "bands",
                    "wrap",
                    "rim",
                    "rim_power",
                    "highlight",
                    "highlight_size",
                    "painterly",
                    "roughness",
                    "albedo",
                    "local_color",
                    "rim_color",
                    "highlight_color",
                ],
                "properties": {
                    "bands": {"type": "integer", "minimum": LIMITS["bands"][0], "maximum": LIMITS["bands"][1]},
                    "wrap": unit,
                    "rim": {"type": "number", "minimum": LIMITS["rim"][0], "maximum": LIMITS["rim"][1]},
                    "rim_power": {
                        "type": "number",
                        "minimum": LIMITS["rim_power"][0],
                        "maximum": LIMITS["rim_power"][1],
                    },
                    "highlight": {
                        "type": "number",
                        "minimum": LIMITS["highlight"][0],
                        "maximum": LIMITS["highlight"][1],
                    },
                    "highlight_size": {
                        "type": "number",
                        "minimum": LIMITS["highlight_size"][0],
                        "maximum": LIMITS["highlight_size"][1],
                    },
                    "painterly": {
                        "type": "number",
                        "minimum": LIMITS["painterly"][0],
                        "maximum": LIMITS["painterly"][1],
                    },
                    "roughness": unit,
                    "albedo": color,
                    "local_color": color,
                    "rim_color": color,
                    "highlight_color": color,
                },
            },
            "palette": {
                "type": "array",
                "minItems": LIMITS["palette_stops"][0],
                "maxItems": LIMITS["palette_stops"][1],
                "items": color,
            },
            "bands_u8": {
                "type": "array",
                "minItems": LIMITS["bands"][0],
                "maxItems": LIMITS["bands"][1],
                "items": byte_color,
            },
            "ramp_u8": {
                "type": "array",
                "minItems": LIMITS["size"][0],
                "maxItems": LIMITS["size"][1],
                "items": byte_color,
            },
            "files": {
                "type": "object",
                "additionalProperties": False,
                "required": ["shader", "material", "texture", "gltf", "buffer", "document"],
                "properties": {
                    "shader": {"type": "string", "minLength": 1},
                    "material": {"type": "string", "minLength": 1},
                    "texture": {"type": "string", "minLength": 1},
                    "gltf": {"type": "string", "minLength": 1},
                    "buffer": {"type": "string", "minLength": 1},
                    "document": {"type": "string", "minLength": 1},
                },
            },
            "digests": {
                "type": "object",
                "additionalProperties": False,
                "required": ["shader", "material", "texture", "gltf", "buffer"],
                "properties": {
                    "shader": {"type": "string", "pattern": _DIGEST_RE.pattern},
                    "material": {"type": "string", "pattern": _DIGEST_RE.pattern},
                    "texture": {"type": "string", "pattern": _DIGEST_RE.pattern},
                    "gltf": {"type": "string", "pattern": _DIGEST_RE.pattern},
                    "buffer": {"type": "string", "pattern": _DIGEST_RE.pattern},
                },
            },
            "gltf": {
                "type": "object",
                "additionalProperties": False,
                "required": ["unlit", "extensions", "base_color_factor", "sampler", "mesh"],
                "properties": {
                    "unlit": {"type": "boolean", "const": True},
                    "extensions": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 1,
                        "items": {"type": "string", "const": "KHR_materials_unlit"},
                    },
                    "base_color_factor": {
                        "type": "array",
                        "minItems": 4,
                        "maxItems": 4,
                        "items": {"type": "number", "const": 1},
                    },
                    "sampler": {"type": "string", "const": "nearest_clamp"},
                    "mesh": {"type": "string", "const": "quad"},
                },
            },
            "shader": {
                "type": "object",
                "additionalProperties": False,
                "required": ["type", "godot", "uniforms"],
                "properties": {
                    "type": {"type": "string", "const": "spatial"},
                    "godot": {"type": "string", "const": "4"},
                    "uniforms": {
                        "type": "array",
                        "minItems": len(SHADER_UNIFORMS),
                        "maxItems": len(SHADER_UNIFORMS),
                        "items": {"type": "string", "enum": list(SHADER_UNIFORMS)},
                    },
                },
            },
        },
    }


STYLE_SCHEMA: dict[str, Any] = _build_schema()


def _fail(path: str, message: str) -> None:
    raise StyleSchemaError(f"{path}: {message}")


def _matches_type(instance: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(instance, dict)
    if expected == "array":
        return isinstance(instance, list)
    if expected == "string":
        return isinstance(instance, str)
    if expected == "boolean":
        return isinstance(instance, bool)
    if expected == "integer":
        return isinstance(instance, int) and not isinstance(instance, bool)
    if expected == "number":
        return isinstance(instance, (int, float)) and not isinstance(instance, bool) and math.isfinite(float(instance))
    if expected == "null":
        return instance is None
    return False


def _validate(instance: Any, schema: Mapping[str, Any], path: str) -> None:
    if "const" in schema and instance != schema["const"]:
        _fail(path, f"expected {schema['const']!r}, got {instance!r}")
    if "enum" in schema and instance not in schema["enum"]:
        _fail(path, f"{instance!r} is not one of {list(schema['enum'])!r}")
    expected = schema.get("type")
    if expected is not None:
        options = expected if isinstance(expected, list) else [expected]
        if not any(_matches_type(instance, item) for item in options):
            _fail(path, f"expected type {expected}, got {type(instance).__name__}")
    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            _fail(path, f"shorter than {schema['minLength']}")
        if "pattern" in schema and re.fullmatch(schema["pattern"], instance) is None:
            _fail(path, f"does not match {schema['pattern']}")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            _fail(path, f"{instance} is below {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            _fail(path, f"{instance} is above {schema['maximum']}")
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            _fail(path, f"needs at least {schema['minItems']} items")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            _fail(path, f"needs at most {schema['maxItems']} items")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(instance):
                _validate(item, item_schema, f"{path}[{index}]")
    if isinstance(instance, dict) and "properties" in schema:
        required = schema.get("required", [])
        for key in required:
            if key not in instance:
                _fail(path, f"missing {key!r}")
        properties = schema["properties"]
        additional = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in properties:
                _validate(value, properties[key], f"{path}.{key}")
            elif additional is False:
                _fail(path, f"unexpected property {key!r}")


def _center_index(band: int, bands: int, size: int) -> int:
    """Texel whose center is the sample Godot takes for this flat cel band."""
    return ((2 * band + 1) * size) // (2 * bands)


def _band_of_texel(index: int, bands: int, size: int) -> int:
    return min(bands - 1, ((2 * index + 1) * bands) // (2 * size))


def validate_style(document: Mapping[str, Any]) -> None:
    """Raise StyleSchemaError when ``document`` is not a style profile.

    Structural checks follow ``STYLE_SCHEMA``. Cross checks tie the ramp to
    the palette: each cel band's center texel is that band's flat color, and
    ``size`` is wide enough for those centers.
    """
    _validate(document, STYLE_SCHEMA, "$")
    if not isinstance(document, dict):
        _fail("$", "expected an object")
    parameters = document["parameters"]
    bands = parameters["bands"]
    size = document["size"]
    if len(document["bands_u8"]) != bands:
        _fail("$.bands_u8", f"length {len(document['bands_u8'])} does not match bands {bands}")
    if len(document["ramp_u8"]) != size:
        _fail("$.ramp_u8", f"length {len(document['ramp_u8'])} does not match size {size}")
    if size < bands * LIMITS["size_per_band"]:
        _fail("$.size", f"{size} is below {bands * LIMITS['size_per_band']} for {bands} bands")
    if list(document["shader"]["uniforms"]) != list(SHADER_UNIFORMS):
        _fail("$.shader.uniforms", f"expected {list(SHADER_UNIFORMS)!r}")
    for band, color in enumerate(document["bands_u8"]):
        center = _center_index(band, bands, size)
        if _band_of_texel(center, bands, size) != band:
            _fail("$.ramp_u8", f"band {band} center texel {center} is not inside the band")
        if list(document["ramp_u8"][center]) != list(color):
            _fail("$.ramp_u8", f"band {band} center texel {center} is not the flat band color")
    palette_name = document["palette_name"]
    if palette_name is not None and palette_name not in PALETTES:
        _fail("$.palette_name", f"unknown palette {palette_name!r}")


def _require_text(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _require_int(name: str, value: Any, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer, got {value!r}")
    if not low <= value <= high:
        raise ValueError(f"{name} must be from {low} to {high}, got {value}")
    return value


def _require_unit_number(name: str, value: Any, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number) or not low <= number <= high:
        raise ValueError(f"{name} must be from {low} to {high}, got {value!r}")
    return round(number, 6)


def _as_u8_color(name: str, value: Any) -> _Color:
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 3:
        raise TypeError(f"{name} must be an RGB triple, got {value!r}")
    channels: list[int] = []
    for index, channel in enumerate(value):
        number = _require_unit_number(f"{name}[{index}]", channel, 0.0, 1.0)
        channels.append(int(round(number * 255.0)))
    return channels[0], channels[1], channels[2]


def _u8_unit(channel: int) -> float:
    return round(channel / 255.0, 6)


def _color_units(color: _Color) -> list[float]:
    return [_u8_unit(channel) for channel in color]


def _color_list(color: _Color) -> list[int]:
    return [int(color[0]), int(color[1]), int(color[2])]


def _mix_u8(start: _Color, end: _Color, factor: float) -> _Color:
    return tuple(int(round(start[channel] * (1.0 - factor) + end[channel] * factor)) for channel in range(3))


def _sample_stops(stops: Sequence[_Color], t: float) -> _Color:
    if t <= 0.0:
        return stops[0]
    if t >= 1.0:
        return stops[-1]
    scaled = t * (len(stops) - 1)
    index = min(int(math.floor(scaled)), len(stops) - 2)
    factor = scaled - index
    return _mix_u8(stops[index], stops[index + 1], factor)


def _hash_unit(index: int, seed: int, channel: int) -> float:
    n = ((index + 1) * 374761393 + (seed + 1) * 668265263 + (channel + 1) * 1442695041) & 0xFFFFFFFF
    n ^= n >> 13
    n = (n * 1274126177) & 0xFFFFFFFF
    n ^= n >> 16
    return (n & 0xFFFFFF) / 16777215.0


def _wobble(color: _Color, index: int, seed: int, painterly: float) -> _Color:
    span = painterly * 18.0
    shaken: list[int] = []
    for channel in range(3):
        delta = (_hash_unit(index, seed, channel) - 0.5) * 2.0 * span
        shaken.append(max(0, min(255, int(round(color[channel] + delta)))))
    return shaken[0], shaken[1], shaken[2]


def _resolve_palette(palette: str | Sequence[Sequence[float]] | None, profile: Mapping[str, Any]) -> tuple[str | None, list[_Color]]:
    if palette is None:
        name = str(profile["palette"])
        return name, list(PALETTES[name])
    if isinstance(palette, str):
        if palette not in PALETTES:
            raise ValueError(f"palette must be one of {list(PALETTES)}, got {palette!r}")
        return palette, list(PALETTES[palette])
    if isinstance(palette, (str, bytes)) or not isinstance(palette, (list, tuple)):
        raise TypeError(f"palette must be a name or a list of RGB triples, got {palette!r}")
    low, high = LIMITS["palette_stops"]
    if not low <= len(palette) <= high:
        raise ValueError(f"palette must have {low} to {high} stops, got {len(palette)}")
    return None, [_as_u8_color(f"palette[{index}]", stop) for index, stop in enumerate(palette)]


def _band_colors(stops: Sequence[_Color], bands: int) -> list[_Color]:
    colors: list[_Color] = []
    for band in range(bands):
        t = 0.0 if bands == 1 else band / (bands - 1)
        colors.append(_sample_stops(stops, t))
    return colors


def _ramp_pixels(band_colors: Sequence[_Color], bands: int, size: int, painterly: float, seed: int) -> list[_Color]:
    centers = {band: _center_index(band, bands, size) for band in range(bands)}
    for band, center in centers.items():
        if _band_of_texel(center, bands, size) != band:
            raise RuntimeError(f"band {band} center texel {center} fell outside the band")
    pixels: list[_Color] = []
    center_values = set(centers.values())
    for index in range(size):
        band = _band_of_texel(index, bands, size)
        color = band_colors[band]
        if painterly > 0.0 and index not in center_values:
            color = _wobble(color, index, seed, painterly)
        pixels.append(color)
    for band, center in centers.items():
        pixels[center] = band_colors[band]
    return pixels


def _fmt(value: float) -> str:
    return f"{float(value):.6f}"


def _vec4(color: Sequence[float]) -> str:
    return f"vec4({_fmt(color[0])}, {_fmt(color[1])}, {_fmt(color[2])}, 1.000000)"


def _shader_source(name: str, profile: str, parameters: Mapping[str, Any], size: int) -> str:
    albedo = parameters["albedo"]
    rim = parameters["rim_color"]
    highlight = parameters["highlight_color"]
    return "\n".join(
        [
            "shader_type spatial;",
            "render_mode ambient_light_disabled, cull_back;",
            f"// blinder-style {SCHEMA_VERSION}",
            f"// profile: {profile}",
            f"// ramp: {name}.ramp.png",
            "// Assign cel_ramp to that ramp. albedo_color multiplies it and defaults to white,",
            "// so a unit white light reproduces the ramp sRGB values. Rim and the specular",
            "// spark are view-dependent and are not part of the unlit glTF bake.",
            f"uniform vec4 albedo_color : source_color = {_vec4(albedo)};",
            "uniform sampler2D cel_ramp : source_color, hint_default_white, filter_nearest, repeat_disable;",
            f"uniform float ramp_size : hint_range(8.0, 256.0, 1.0) = {_fmt(float(size))};",
            f"uniform float bands : hint_range(2.0, 8.0, 1.0) = {_fmt(float(parameters['bands']))};",
            f"uniform float wrap : hint_range(0.0, 1.0) = {_fmt(parameters['wrap'])};",
            f"uniform float painterly_amount : hint_range(0.0, 1.0) = {_fmt(parameters['painterly'])};",
            f"uniform float rim_strength : hint_range(0.0, 1.0) = {_fmt(parameters['rim'])};",
            f"uniform float rim_power : hint_range(0.5, 8.0) = {_fmt(parameters['rim_power'])};",
            f"uniform vec4 rim_color : source_color = {_vec4(rim)};",
            f"uniform float highlight_strength : hint_range(0.0, 1.0) = {_fmt(parameters['highlight'])};",
            f"uniform float highlight_size : hint_range(0.02, 1.0) = {_fmt(parameters['highlight_size'])};",
            f"uniform vec4 highlight_color : source_color = {_vec4(highlight)};",
            f"uniform float roughness_amount : hint_range(0.0, 1.0) = {_fmt(parameters['roughness'])};",
            "",
            "// Compatibility supplies sRGB samples while custom lighting accumulates linear energy.",
            "vec3 light_color_linear(vec3 c) {",
            "    if (!OUTPUT_IS_SRGB) { return c; }",
            "    return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c));",
            "}",
            "",
            "void fragment() {",
            "    // White albedo keeps the engine's diffuse multiply from tinting the ramp.",
            "    // albedo_color is applied in light() and defaults to white.",
            "    ALBEDO = vec3(1.0);",
            "    ROUGHNESS = roughness_amount;",
            "    SPECULAR = 0.5;",
            "}",
            "",
            "void light() {",
            "    float ndotl = dot(NORMAL, LIGHT);",
            "    float wrapped = clamp((ndotl + wrap) / (1.0 + wrap), 0.0, 1.0);",
            "    int size_i = int(ramp_size);",
            "    int bands_i = int(bands);",
            "    int band_i = int(floor(min(wrapped, 0.999999) * bands));",
            "    band_i = clamp(band_i, 0, bands_i - 1);",
            "    int center_i = ((2 * band_i + 1) * size_i) / (2 * bands_i);",
            "    int band_lo = (2 * band_i * size_i + bands_i - 1) / (2 * bands_i);",
            "    int band_hi = (2 * (band_i + 1) * size_i + bands_i - 1) / (2 * bands_i) - 1;",
            "    // Hash discrete UV brush cells, never continuously interpolated coordinates.",
            "    vec2 brush = floor(UV * vec2(72.0, 192.0));",
            "    float grain = fract(sin(dot(brush, vec2(12.9898, 78.233))) * 43758.5453);",
            "    float jitter = (grain - 0.5) * painterly_amount * float(band_hi - band_lo);",
            "    float texel = clamp(float(center_i) + jitter, float(band_lo), float(band_hi));",
            "    float u = (floor(texel) + 0.5) / ramp_size;",
            "    vec3 ramp_color = texture(cel_ramp, vec2(u, 0.5)).rgb;",
            "    vec3 diffuse = light_color_linear(ramp_color) * light_color_linear(albedo_color.rgb);",
            "    DIFFUSE_LIGHT += diffuse * ATTENUATION * LIGHT_COLOR / PI;",
            "    float fresnel = pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), rim_power);",
            "    float rim_lit = max(ATTENUATION, 0.25);",
            "    DIFFUSE_LIGHT += fresnel * rim_strength * light_color_linear(rim_color.rgb) * rim_lit * LIGHT_COLOR / PI;",
            "    vec3 half_vec = VIEW + LIGHT;",
            "    float half_len = length(half_vec);",
            "    half_vec = half_len > 0.001 ? half_vec / half_len : VIEW;",
            "    float ndoth = clamp(dot(NORMAL, half_vec), 0.0, 1.0);",
            "    float gloss = mix(96.0, 8.0, highlight_size);",
            "    float spark = smoothstep(0.72, 0.98, pow(ndoth, gloss));",
            "    SPECULAR_LIGHT += spark * highlight_strength * light_color_linear(highlight_color.rgb) * ATTENUATION * LIGHT_COLOR / PI;",
            "}",
            "",
        ]
    )


_OUTLINE_SHADER = """shader_type spatial;
render_mode unshaded, cull_front, shadows_disabled;
uniform float width_px;
uniform vec3 ink : source_color;

void vertex() {
    vec4 clip = PROJECTION_MATRIX * MODELVIEW_MATRIX * vec4(VERTEX, 1.0);
    vec4 dir = PROJECTION_MATRIX * vec4(MODELVIEW_NORMAL_MATRIX * NORMAL, 0.0);
    // Differentiate the perspective divide before normalizing in pixel space.
    vec2 pixel = (dir.xy * clip.w - clip.xy * dir.w) * VIEWPORT_SIZE;
    clip.xy += (2.0 * width_px * clip.w / VIEWPORT_SIZE) * pixel / max(length(pixel), 0.00001);
    POSITION = clip;
}

void fragment() {
    ALBEDO = ink;
}
"""


def _godot_material(name: str, parameters: Mapping[str, Any], size: int, *, relative=False, outline=None) -> str:
    albedo = parameters["albedo"]
    rim = parameters["rim_color"]
    highlight = parameters["highlight_color"]
    prefix = "" if relative else "res://"

    def color_line(uniform: str, rgb: Sequence[float]) -> str:
        return (
            f"shader_parameter/{uniform} = Color({_fmt(rgb[0])}, {_fmt(rgb[1])}, {_fmt(rgb[2])}, 1.0)"
        )

    lines = [
        f'[gd_resource type="ShaderMaterial" load_steps={5 if outline else 3} format=3]',
        "",
        f'[ext_resource type="Shader" path="{prefix}{name}.gdshader" id="1_shader"]',
        f'[ext_resource type="Texture2D" path="{prefix}{name}.ramp.png" id="2_ramp"]',
        "",
    ]
    if outline:
        # Keep the extra pass in the material so moving or verifying the trio
        # of published resources still works without an extra shader file.
        lines.extend([
            '[sub_resource type="Shader" id="InkShader"]',
            f'code = {json.dumps(_OUTLINE_SHADER)}',
            "",
            '[sub_resource type="ShaderMaterial" id="InkPass"]',
            'shader = SubResource("InkShader")',
            f'shader_parameter/width_px = {_fmt(outline["width_px"])}',
            color_line("ink", outline["color"]),
            "",
        ])
    lines.append("[resource]")
    if outline:
        lines.append('next_pass = SubResource("InkPass")')
    lines.extend([
        'shader = ExtResource("1_shader")',
        'shader_parameter/cel_ramp = ExtResource("2_ramp")',
        color_line("albedo_color", albedo),
        f"shader_parameter/ramp_size = {_fmt(float(size))}",
        f"shader_parameter/bands = {_fmt(float(parameters['bands']))}",
        f"shader_parameter/wrap = {_fmt(parameters['wrap'])}",
        f"shader_parameter/painterly_amount = {_fmt(parameters['painterly'])}",
        f"shader_parameter/rim_strength = {_fmt(parameters['rim'])}",
        f"shader_parameter/rim_power = {_fmt(parameters['rim_power'])}",
        color_line("rim_color", rim),
        f"shader_parameter/highlight_strength = {_fmt(parameters['highlight'])}",
        f"shader_parameter/highlight_size = {_fmt(parameters['highlight_size'])}",
        color_line("highlight_color", highlight),
        f"shader_parameter/roughness_amount = {_fmt(parameters['roughness'])}",
        "",
    ])
    return "\n".join(lines)


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _png_bytes(pixels: Sequence[_Color]) -> bytes:
    row = b"\x00" + bytes(channel for pixel in pixels for channel in pixel)
    ihdr = struct.pack(">IIBBBBB", len(pixels), 1, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(row, 9))
        + _png_chunk(b"IEND", b"")
    )


def _geometry_buffer() -> bytes:
    positions = (-0.5, -0.5, 0.0, 0.5, -0.5, 0.0, 0.5, 0.5, 0.0, -0.5, 0.5, 0.0)
    normals = (0.0, 0.0, 1.0) * 4
    uvs = (0.0, 1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0)
    indices = (0, 1, 2, 0, 2, 3)
    return struct.pack("<12f", *positions) + struct.pack("<12f", *normals) + struct.pack("<8f", *uvs) + struct.pack("<6H", *indices)


def _gltf_document(name: str, parameters: Mapping[str, Any], bands_u8: Sequence[Sequence[int]], seed: int, palette_name: str | None, profile: str) -> dict[str, Any]:
    buffer = _geometry_buffer()
    return {
        "asset": {"version": "2.0", "generator": f"blinder.stylize {SCHEMA_VERSION}"},
        "extensionsUsed": ["KHR_materials_unlit"],
        "extensionsRequired": ["KHR_materials_unlit"],
        "scene": 0,
        "scenes": [{"name": name, "nodes": [0]}],
        "nodes": [{"name": name, "mesh": 0}],
        "meshes": [
            {
                "name": name,
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
                        "indices": 3,
                        "material": 0,
                        "mode": 4,
                    }
                ],
            }
        ],
        "materials": [
            {
                "name": name,
                "pbrMetallicRoughness": {
                    "baseColorFactor": [1, 1, 1, 1],
                    "baseColorTexture": {"index": 0},
                    "metallicFactor": 0,
                    "roughnessFactor": 1,
                },
                "extensions": {"KHR_materials_unlit": {}},
                "extras": {
                    "blinder_style": {
                        "schema_version": SCHEMA_VERSION,
                        "profile": profile,
                        "palette_name": palette_name,
                        "seed": seed,
                        "bands_u8": [list(color) for color in bands_u8],
                        "parameters": parameters,
                    }
                },
            }
        ],
        "textures": [{"sampler": 0, "source": 0}],
        "samplers": [{"magFilter": 9728, "minFilter": 9728, "wrapS": 33071, "wrapT": 33071}],
        "images": [{"uri": f"{name}.ramp.png", "mimeType": "image/png"}],
        "buffers": [{"uri": f"{name}.bin", "byteLength": len(buffer)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 48, "target": 34962},
            {"buffer": 0, "byteOffset": 48, "byteLength": 48, "target": 34962},
            {"buffer": 0, "byteOffset": 96, "byteLength": 32, "target": 34962},
            {"buffer": 0, "byteOffset": 128, "byteLength": 12, "target": 34963},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 4,
                "type": "VEC3",
                "min": [-0.5, -0.5, 0],
                "max": [0.5, 0.5, 0],
            },
            {
                "bufferView": 1,
                "componentType": 5126,
                "count": 4,
                "type": "VEC3",
                "min": [0, 0, 1],
                "max": [0, 0, 1],
            },
            {"bufferView": 2, "componentType": 5126, "count": 4, "type": "VEC2"},
            {"bufferView": 3, "componentType": 5123, "count": 6, "type": "SCALAR"},
        ],
    }


def _digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _write_bytes(path: str, data: bytes) -> None:
    with open(path, "wb") as handle:
        handle.write(data)


def _prepare_output_dir(output_dir: str) -> str:
    raw = _require_text("output_dir", output_dir)
    absolute = os.path.abspath(raw)
    if os.path.exists(absolute) and not os.path.isdir(absolute):
        raise ValueError(f"output_dir is not a directory: {absolute}")
    os.makedirs(absolute, exist_ok=True)
    return absolute


def _resolve_name(name: str | None, profile: str, palette_name: str | None) -> str:
    if name is None:
        resolved = f"{profile}_{palette_name or 'custom'}"
    else:
        if not isinstance(name, str):
            raise TypeError(f"name must be a string, got {name!r}")
        resolved = name
    if _NAME_RE.fullmatch(resolved) is None:
        raise ValueError(
            f"name must be 1 to {LIMITS['name_length'][1]} characters from [A-Za-z0-9_-], got {resolved!r}"
        )
    return resolved


def generate_style(
    output_dir: str,
    *,
    profile: str = "cel",
    name: str | None = None,
    palette: str | Sequence[Sequence[float]] | None = None,
    bands: int | None = None,
    rim: float | None = None,
    rim_power: float | None = None,
    highlight: float | None = None,
    highlight_size: float | None = None,
    wrap: float | None = None,
    painterly: float | None = None,
    roughness: float | None = None,
    seed: int = 0,
    size: int = 64,
    albedo: Sequence[float] | None = None,
    rim_color: Sequence[float] | None = None,
    highlight_color: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Write one NPR style profile and return its JSON document.

    ``profile`` is ``cel``, ``toon``, ``painterly``, or ``ink``. ``palette`` is a
    painterly palette name or 2 to 8 sRGB RGB triples in shadow-to-light order.
    Omitted numeric arguments use the profile. ``albedo`` tints the ramp in the
    Godot shader and defaults to white so the lit diffuse color matches the
    baked ramp. ``local_color`` in the result is the middle cel band.

    Files, all inside ``output_dir``:

    - ``{name}.gdshader`` — Godot 4 spatial shader
    - ``{name}.tres`` — ShaderMaterial whose ``res://`` paths match those filenames
    - ``{name}.ramp.png`` — 8-bit sRGB cel ramp, one pixel tall
    - ``{name}.gltf`` and ``{name}.bin`` — unlit glTF quad using that ramp
    - ``{name}.style.json`` — this document

    The glTF material does not evaluate rim light or the specular spark. Band
    centers of the ramp stay on the flat palette color; ``painterly`` above 0
    varies the other texels from ``seed``.
    """
    if not isinstance(profile, str) or profile not in STYLE_PROFILES:
        raise ValueError(f"profile must be one of {list(STYLE_PROFILES)}, got {profile!r}")
    chosen = STYLE_PROFILES[profile]
    palette_name, stops = _resolve_palette(palette, chosen)
    resolved_bands = chosen["bands"] if bands is None else _require_int("bands", bands, *LIMITS["bands"])
    resolved_size = _require_int("size", size, *LIMITS["size"])
    if resolved_size < resolved_bands * LIMITS["size_per_band"]:
        raise ValueError(
            f"size must be at least {resolved_bands * LIMITS['size_per_band']} for {resolved_bands} bands, got {resolved_size}"
        )
    resolved_seed = _require_int("seed", seed, *LIMITS["seed"])
    numbers = {
        "wrap": ("wrap", LIMITS["wrap"]),
        "rim": ("rim", LIMITS["rim"]),
        "rim_power": ("rim_power", LIMITS["rim_power"]),
        "highlight": ("highlight", LIMITS["highlight"]),
        "highlight_size": ("highlight_size", LIMITS["highlight_size"]),
        "painterly": ("painterly", LIMITS["painterly"]),
        "roughness": ("roughness", LIMITS["roughness"]),
    }
    provided = {
        "wrap": wrap,
        "rim": rim,
        "rim_power": rim_power,
        "highlight": highlight,
        "highlight_size": highlight_size,
        "painterly": painterly,
        "roughness": roughness,
    }
    resolved: dict[str, float] = {}
    for key, (label, bounds) in numbers.items():
        value = provided[key]
        resolved[key] = float(chosen[key]) if value is None else _require_unit_number(label, value, bounds[0], bounds[1])

    flat = _band_colors(stops, resolved_bands)
    local = flat[resolved_bands // 2]
    albedo_u8 = (255, 255, 255) if albedo is None else _as_u8_color("albedo", albedo)
    rim_u8 = flat[-1] if rim_color is None else _as_u8_color("rim_color", rim_color)
    highlight_u8 = (
        _mix_u8(flat[-1], (255, 255, 255), 0.55) if highlight_color is None else _as_u8_color("highlight_color", highlight_color)
    )
    pixels = _ramp_pixels(flat, resolved_bands, resolved_size, resolved["painterly"], resolved_seed)
    resolved_name = _resolve_name(name, profile, palette_name)
    destination = _prepare_output_dir(output_dir)

    parameters: dict[str, Any] = {
        "bands": resolved_bands,
        "wrap": resolved["wrap"],
        "rim": resolved["rim"],
        "rim_power": resolved["rim_power"],
        "highlight": resolved["highlight"],
        "highlight_size": resolved["highlight_size"],
        "painterly": resolved["painterly"],
        "roughness": resolved["roughness"],
        "albedo": _color_units(albedo_u8),
        "local_color": _color_units(local),
        "rim_color": _color_units(rim_u8),
        "highlight_color": _color_units(highlight_u8),
    }
    bands_u8 = [_color_list(color) for color in flat]
    ramp_u8 = [_color_list(color) for color in pixels]
    shader_text = _shader_source(resolved_name, profile, parameters, resolved_size)
    material_text = _godot_material(resolved_name, parameters, resolved_size)
    png_data = _png_bytes(pixels)
    buffer_data = _geometry_buffer()
    gltf_object = _gltf_document(resolved_name, parameters, bands_u8, resolved_seed, palette_name, profile)
    gltf_text = json.dumps(gltf_object, indent=2) + "\n"
    files = {
        "shader": os.path.join(destination, f"{resolved_name}.gdshader"),
        "material": os.path.join(destination, f"{resolved_name}.tres"),
        "texture": os.path.join(destination, f"{resolved_name}.ramp.png"),
        "gltf": os.path.join(destination, f"{resolved_name}.gltf"),
        "buffer": os.path.join(destination, f"{resolved_name}.bin"),
        "document": os.path.join(destination, f"{resolved_name}.style.json"),
    }
    encoded = {
        "shader": shader_text.encode("utf-8"),
        "material": material_text.encode("utf-8"),
        "texture": png_data,
        "gltf": gltf_text.encode("utf-8"),
        "buffer": buffer_data,
    }
    document: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "name": resolved_name,
        "profile": profile,
        "description": str(chosen["description"]),
        "palette_name": palette_name,
        "seed": resolved_seed,
        "size": resolved_size,
        "parameters": parameters,
        "palette": [_color_units(color) for color in stops],
        "bands_u8": bands_u8,
        "ramp_u8": ramp_u8,
        "files": files,
        "digests": {key: _digest(encoded[key]) for key in ("shader", "material", "texture", "gltf", "buffer")},
        "gltf": {
            "unlit": True,
            "extensions": ["KHR_materials_unlit"],
            "base_color_factor": [1.0, 1.0, 1.0, 1.0],
            "sampler": "nearest_clamp",
            "mesh": "quad",
        },
        "shader": {"type": "spatial", "godot": "4", "uniforms": list(SHADER_UNIFORMS)},
    }
    validate_style(document)
    for key, data in encoded.items():
        _write_bytes(files[key], data)
    _write_bytes(files["document"], (json.dumps(document, indent=2) + "\n").encode("utf-8"))
    return document


__all__ = [
    "LIMITS",
    "PALETTES",
    "SCHEMA_VERSION",
    "SHADER_UNIFORMS",
    "STYLE_PROFILES",
    "STYLE_SCHEMA",
    "StyleSchemaError",
    "generate_style",
    "list_palettes",
    "list_style_profiles",
    "validate_style",
]
