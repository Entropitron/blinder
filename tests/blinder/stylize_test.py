#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""NPR style profiles: schema, palette, Godot shader, and unlit glTF ramp.

The source module is inserted onto ``blinder.__path__`` so this tree is what
runs, including when the installed binary does not ship ``stylize.py`` yet.

Usage:
    python3 tests/blinder/stylize_test.py /path/to/blinder
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import subprocess
import tempfile
import textwrap
import zlib
from typing import Any


MARKER = "BLINDER_STYLE_JSON:"
MODULE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "modules", "blinder"))
SHADER_UNIFORMS = (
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


def run_blinder(blinder_bin: str, script_path: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [blinder_bin, "--python", script_path],
        capture_output=True,
        text=True,
        timeout=180,
    )


def extract_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"missing {MARKER}")
    return found


def center_index(band: int, bands: int, size: int) -> int:
    return ((2 * band + 1) * size) // (2 * bands)


def band_of_texel(index: int, bands: int, size: int) -> int:
    return min(bands - 1, ((2 * index + 1) * bands) // (2 * size))


def read_rgb_png(path: str) -> tuple[int, int, list[tuple[int, int, int]]]:
    data = open(path, "rb").read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError(f"{path} is not a PNG")
    pos = 8
    width = height = None
    compressed = b""
    while pos + 12 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        tag = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, bit, color, _comp, _filt, inter = struct.unpack(">IIBBBBB", chunk)
            if bit != 8 or color != 2 or inter != 0:
                raise AssertionError(f"unexpected PNG header {(width, height, bit, color)}")
        elif tag == b"IDAT":
            compressed += chunk
        elif tag == b"IEND":
            break
    if width is None or height is None:
        raise AssertionError("PNG is missing IHDR")
    raw = zlib.decompress(compressed)
    stride = width * 3
    pixels: list[tuple[int, int, int]] = []
    cursor = 0
    for _ in range(height):
        if raw[cursor] != 0:
            raise AssertionError("PNG row is filtered")
        cursor += 1
        row = raw[cursor : cursor + stride]
        cursor += stride
        for index in range(width):
            pixel = row[index * 3 : index * 3 + 3]
            pixels.append((pixel[0], pixel[1], pixel[2]))
    if len(pixels) != width * height:
        raise AssertionError("PNG row length does not match IHDR")
    return width, height, pixels


def digest(path: str) -> str:
    return "sha256:" + hashlib.sha256(open(path, "rb").read()).hexdigest()


def fmt(value: float) -> str:
    return f"{float(value):.6f}"


def vec4(color: list[float]) -> str:
    return f"vec4({fmt(color[0])}, {fmt(color[1])}, {fmt(color[2])}, 1.000000)"


def canonical(document: dict[str, Any]) -> dict[str, Any]:
    cloned = json.loads(json.dumps(document))
    cloned["files"] = {key: os.path.basename(value) for key, value in cloned["files"].items()}
    return cloned


def assert_shader(path: str, document: dict[str, Any]) -> None:
    text = open(path, encoding="utf-8").read()
    parameters = document["parameters"]
    if not text.startswith("shader_type spatial;\n"):
        raise AssertionError("shader does not start with shader_type spatial")
    required = (
        "render_mode ambient_light_disabled, cull_back;",
        f"// blinder-style 1.0",
        f"// profile: {document['profile']}",
        f"// ramp: {document['name']}.ramp.png",
        "void fragment() {",
        "void light() {",
        "ALBEDO = vec3(1.0);",
        "DIFFUSE_LIGHT += ramp_color * albedo_color.rgb * ATTENUATION * LIGHT_COLOR / PI;",
        "SPECULAR_LIGHT += spark * highlight_strength * highlight_color.rgb * ATTENUATION * LIGHT_COLOR / PI;",
        "texture(cel_ramp, vec2(u, 0.5)).rgb;",
        f"uniform vec4 albedo_color : source_color = {vec4(parameters['albedo'])};",
        "uniform sampler2D cel_ramp : source_color, hint_default_white, filter_nearest, repeat_disable;",
        f"uniform float ramp_size : hint_range(8.0, 256.0, 1.0) = {fmt(document['size'])};",
        f"uniform float bands : hint_range(2.0, 8.0, 1.0) = {fmt(parameters['bands'])};",
        f"uniform float wrap : hint_range(0.0, 1.0) = {fmt(parameters['wrap'])};",
        f"uniform float painterly_amount : hint_range(0.0, 1.0) = {fmt(parameters['painterly'])};",
        f"uniform float rim_strength : hint_range(0.0, 1.0) = {fmt(parameters['rim'])};",
        f"uniform float rim_power : hint_range(0.5, 8.0) = {fmt(parameters['rim_power'])};",
        f"uniform vec4 rim_color : source_color = {vec4(parameters['rim_color'])};",
        f"uniform float highlight_strength : hint_range(0.0, 1.0) = {fmt(parameters['highlight'])};",
        f"uniform float highlight_size : hint_range(0.02, 1.0) = {fmt(parameters['highlight_size'])};",
        f"uniform vec4 highlight_color : source_color = {vec4(parameters['highlight_color'])};",
        f"uniform float roughness_amount : hint_range(0.0, 1.0) = {fmt(parameters['roughness'])};",
    )
    for snippet in required:
        if snippet not in text:
            raise AssertionError(f"shader missing {snippet!r}")
    for uniform in SHADER_UNIFORMS:
        if uniform not in text:
            raise AssertionError(f"shader missing uniform {uniform}")
    if list(document["shader"]["uniforms"]) != list(SHADER_UNIFORMS):
        raise AssertionError(document["shader"]["uniforms"])
    if "/home" in text or document["files"]["document"] in text:
        raise AssertionError("shader contains a local path")


def assert_material(path: str, document: dict[str, Any]) -> None:
    text = open(path, encoding="utf-8").read()
    parameters = document["parameters"]
    name = document["name"]
    required = (
        '[gd_resource type="ShaderMaterial" load_steps=3 format=3]',
        f'[ext_resource type="Shader" path="res://{name}.gdshader" id="1_shader"]',
        f'[ext_resource type="Texture2D" path="res://{name}.ramp.png" id="2_ramp"]',
        'shader = ExtResource("1_shader")',
        'shader_parameter/cel_ramp = ExtResource("2_ramp")',
        f"shader_parameter/bands = {fmt(parameters['bands'])}",
        f"shader_parameter/rim_strength = {fmt(parameters['rim'])}",
        f"shader_parameter/highlight_strength = {fmt(parameters['highlight'])}",
        f"shader_parameter/painterly_amount = {fmt(parameters['painterly'])}",
    )
    for snippet in required:
        if snippet not in text:
            raise AssertionError(f"Godot material missing {snippet!r}")
    if "/home" in text or text.count("res://") != 2:
        raise AssertionError("Godot material paths are not project-root res:// names")


def assert_gltf(path: str, document: dict[str, Any]) -> None:
    gltf = json.loads(open(path, encoding="utf-8").read())
    name = document["name"]
    if gltf["asset"] != {"version": "2.0", "generator": "blinder.stylize 1.0"}:
        raise AssertionError(gltf["asset"])
    if gltf["extensionsUsed"] != ["KHR_materials_unlit"] or gltf["extensionsRequired"] != ["KHR_materials_unlit"]:
        raise AssertionError("glTF is not marked KHR_materials_unlit")
    material = gltf["materials"][0]
    if material["extensions"] != {"KHR_materials_unlit": {}}:
        raise AssertionError(material["extensions"])
    pbr = material["pbrMetallicRoughness"]
    if pbr["baseColorFactor"] != [1, 1, 1, 1] or pbr["metallicFactor"] != 0 or pbr["roughnessFactor"] != 1:
        raise AssertionError(pbr)
    if pbr["baseColorTexture"] != {"index": 0}:
        raise AssertionError(pbr["baseColorTexture"])
    if gltf["images"] != [{"uri": f"{name}.ramp.png", "mimeType": "image/png"}]:
        raise AssertionError(gltf["images"])
    if gltf["samplers"] != [{"magFilter": 9728, "minFilter": 9728, "wrapS": 33071, "wrapT": 33071}]:
        raise AssertionError(gltf["samplers"])
    primitive = gltf["meshes"][0]["primitives"][0]
    if primitive["material"] != 0 or primitive["mode"] != 4 or primitive["indices"] != 3:
        raise AssertionError(primitive)
    if primitive["attributes"] != {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2}:
        raise AssertionError(primitive["attributes"])
    position = gltf["accessors"][0]
    if position["min"] != [-0.5, -0.5, 0] or position["max"] != [0.5, 0.5, 0] or position["count"] != 4:
        raise AssertionError(position)
    buffer_path = os.path.join(os.path.dirname(path), gltf["buffers"][0]["uri"])
    blob = open(buffer_path, "rb").read()
    if gltf["buffers"][0]["byteLength"] != len(blob) or len(blob) != 140:
        raise AssertionError("glTF buffer length does not match the quad")
    xs = struct.unpack_from("<3f", blob, 0)
    if xs != (-0.5, -0.5, 0.0):
        raise AssertionError(xs)
    if struct.unpack_from("<6H", blob, 128) != (0, 1, 2, 0, 2, 3):
        raise AssertionError("glTF indices are not the unit quad")
    extras = material["extras"]["blinder_style"]
    if extras["profile"] != document["profile"] or extras["seed"] != document["seed"]:
        raise AssertionError(extras)
    if extras["bands_u8"] != document["bands_u8"] or extras["parameters"] != document["parameters"]:
        raise AssertionError("glTF extras do not match the style document")
    if extras["palette_name"] != document["palette_name"]:
        raise AssertionError(extras["palette_name"])
    raw = open(path, encoding="utf-8").read()
    if "/home" in raw or document["files"]["texture"] in raw:
        raise AssertionError("glTF contains a local path")


def assert_ramp(document: dict[str, Any]) -> None:
    width, height, pixels = read_rgb_png(document["files"]["texture"])
    bands = document["parameters"]["bands"]
    size = document["size"]
    if width != size or height != 1 or len(pixels) != size:
        raise AssertionError(f"ramp is {width}x{height}, expected {size}x1")
    ramp = [list(pixel) for pixel in pixels]
    if ramp != document["ramp_u8"]:
        raise AssertionError("PNG texels do not match ramp_u8")
    for band, color in enumerate(document["bands_u8"]):
        center = center_index(band, bands, size)
        if band_of_texel(center, bands, size) != band or ramp[center] != color:
            raise AssertionError(f"band {band} center {center} is {ramp[center]}, expected {color}")
    if document["parameters"]["painterly"] == 0:
        for index, pixel in enumerate(ramp):
            if pixel != document["bands_u8"][band_of_texel(index, bands, size)]:
                raise AssertionError(f"flat ramp texel {index} left its band")
    else:
        varied = False
        for index, pixel in enumerate(ramp):
            if pixel != document["bands_u8"][band_of_texel(index, bands, size)]:
                varied = True
                break
        if not varied:
            raise AssertionError("painterly ramp has no brush variation")
    for key, filename in document["files"].items():
        if key == "document":
            continue
        if document["digests"][key] != digest(filename):
            raise AssertionError(f"digest mismatch for {key}")
    disk = json.loads(open(document["files"]["document"], encoding="utf-8").read())
    if disk != json.loads(json.dumps(document)):
        raise AssertionError("style.json does not match generate_style's return value")


def assert_document(document: dict[str, Any]) -> None:
    if document["schema_version"] != "1.0" or document["shader"] != {
        "type": "spatial",
        "godot": "4",
        "uniforms": list(SHADER_UNIFORMS),
    }:
        raise AssertionError("style document shader descriptor changed")
    if document["gltf"]["unlit"] is not True or document["gltf"]["extensions"] != ["KHR_materials_unlit"]:
        raise AssertionError(document["gltf"])
    if document["gltf"]["base_color_factor"] != [1.0, 1.0, 1.0, 1.0]:
        raise AssertionError(document["gltf"]["base_color_factor"])
    local = document["bands_u8"][document["parameters"]["bands"] // 2]
    expected_local = [round(channel / 255.0, 6) for channel in local]
    if document["parameters"]["local_color"] != expected_local:
        raise AssertionError(document["parameters"]["local_color"])
    assert_ramp(document)
    assert_shader(document["files"]["shader"], document)
    assert_material(document["files"]["material"], document)
    assert_gltf(document["files"]["gltf"], document)


INNER = r"""
import json
import os
import traceback

MODULE = __MODULE__
ROOT = __ROOT__

def main():
    import blinder
    blinder.__path__.insert(0, MODULE)
    import importlib
    stylize = importlib.import_module("blinder.stylize")
    loaded = os.path.realpath(stylize.__file__)
    expected = os.path.realpath(os.path.join(MODULE, "stylize.py"))
    if loaded != expected:
        raise SystemExit("loaded %s, expected %s" % (loaded, expected))

    def expect(label, fn, exc_type):
        try:
            fn()
        except exc_type as exc:
            text = "%s: %s" % (exc_type.__name__, exc)
            if label not in str(exc):
                raise AssertionError("%s message %r does not mention %s" % (label, text, label))
            return text
        except Exception as exc:
            raise AssertionError("%s raised %s: %s" % (label, type(exc).__name__, exc)) from exc
        raise AssertionError("%s did not raise %s" % (label, exc_type.__name__))

    def case(folder, **kwargs):
        return stylize.generate_style(os.path.join(ROOT, folder), **kwargs)

    cel_a = case("cel_a", profile="cel", seed=1)
    cel_b = case("cel_b", profile="cel", seed=1)
    cel_seed0 = case("cel_seed0", profile="cel", seed=0)
    painterly_a = case("painterly_a", profile="painterly", seed=0, size=48)
    painterly_b = case("painterly_b", profile="painterly", seed=0, size=48)
    painterly_seed1 = case("painterly_seed1", profile="painterly", seed=1, size=48)
    custom = case(
        "custom",
        profile="toon",
        name="CustomLook",
        palette=[[0, 0, 0], [1, 0, 0], [1, 1, 1]],
        bands=3,
        painterly=0,
        size=24,
        wrap=0,
    )
    override = case(
        "override",
        profile="cel",
        name="Tinted",
        palette="watercolor",
        bands=4,
        rim=0,
        highlight=1,
        size=32,
        albedo=[0.5, 0, 0],
        rim_color=[0, 1, 0],
        highlight_color=[0, 0, 1],
    )
    ink = case("ink", profile="ink")
    toon = case("toon", profile="toon")
    documents = [cel_a, cel_b, cel_seed0, painterly_a, painterly_b, painterly_seed1, custom, override, ink, toon]
    for document in documents:
        stylize.validate_style(document)
        disk = json.loads(open(document["files"]["document"], encoding="utf-8").read())
        if disk != json.loads(json.dumps(document)):
            raise AssertionError("return value drifted from " + document["files"]["document"])

    palette_cases = []
    for palette_name in stylize.list_palettes():
        document = case("palettes", profile="cel", palette=palette_name, name="pal_" + palette_name, size=16, bands=3)
        stylize.validate_style(document)
        palette_cases.append(palette_name)

    def tamper(document, label, mutate):
        cloned = json.loads(json.dumps(document))
        mutate(cloned)
        try:
            stylize.validate_style(cloned)
        except stylize.StyleSchemaError as exc:
            return "%s: %s" % (type(exc).__name__, exc)
        raise AssertionError("%s did not fail schema validation" % label)

    def spoil_center(cloned):
        bands = cloned["parameters"]["bands"]
        size = cloned["size"]
        center = ((2 * 0 + 1) * size) // (2 * bands)
        cloned["ramp_u8"][center] = [9, 9, 9] if cloned["ramp_u8"][center] != [9, 9, 9] else [8, 8, 8]

    blocked = os.path.join(ROOT, "not_a_directory")
    open(blocked, "w", encoding="utf-8").write("x")
    errors = {
        "profile": expect("profile", lambda: stylize.generate_style(ROOT, profile="nope"), ValueError),
        "palette": expect("palette", lambda: stylize.generate_style(ROOT, palette="nope"), ValueError),
        "palette_stops": expect("palette", lambda: stylize.generate_style(ROOT, palette=[[0, 0, 0]]), ValueError),
        "palette_channel": expect("palette", lambda: stylize.generate_style(ROOT, palette=[[0, 0, 2]]), ValueError),
        "bands": expect("bands", lambda: stylize.generate_style(ROOT, bands=1), ValueError),
        "bands_type": expect("bands", lambda: stylize.generate_style(ROOT, bands=True), TypeError),
        "size": expect("size", lambda: stylize.generate_style(ROOT, size=8, bands=8), ValueError),
        "rim": expect("rim", lambda: stylize.generate_style(ROOT, rim=1.5), ValueError),
        "rim_type": expect("rim", lambda: stylize.generate_style(ROOT, rim="high"), TypeError),
        "seed": expect("seed", lambda: stylize.generate_style(ROOT, seed=-1), ValueError),
        "name": expect("name", lambda: stylize.generate_style(ROOT, name="../evil"), ValueError),
        "output_dir": expect("output_dir", lambda: stylize.generate_style("  "), ValueError),
        "output_dir_file": expect("output_dir", lambda: stylize.generate_style(blocked), ValueError),
        "highlight_size": expect("highlight_size", lambda: stylize.generate_style(ROOT, highlight_size=0), ValueError),
        "painterly": expect("painterly", lambda: stylize.generate_style(ROOT, painterly=2), ValueError),
    }
    schema_errors = {
        "extra": tamper(cel_a, "extra", lambda cloned: cloned.__setitem__("notes", "x")),
        "profile": tamper(cel_a, "profile", lambda cloned: cloned.__setitem__("profile", "nope")),
        "center": tamper(cel_a, "center", spoil_center),
        "unlit": tamper(cel_a, "unlit", lambda cloned: cloned["gltf"].__setitem__("unlit", False)),
    }
    if not issubclass(stylize.StyleSchemaError, ValueError):
        raise AssertionError("StyleSchemaError must be a ValueError")
    payload = {
        "loaded_from": loaded,
        "profiles": stylize.list_style_profiles(),
        "palettes": stylize.list_palettes(),
        "schema_profiles": list(stylize.STYLE_SCHEMA["properties"]["profile"]["enum"]),
        "schema_palettes": [item for item in stylize.STYLE_SCHEMA["properties"]["palette_name"]["enum"] if item],
        "limits_bands": stylize.LIMITS["bands"],
        "palette_cases": palette_cases,
        "errors": errors,
        "schema_errors": schema_errors,
        "cases": {
            "cel_a": cel_a,
            "cel_b": cel_b,
            "cel_seed0": cel_seed0,
            "painterly_a": painterly_a,
            "painterly_b": painterly_b,
            "painterly_seed1": painterly_seed1,
            "custom": custom,
            "override": override,
            "ink": ink,
            "toon": toon,
        },
    }
    print("BLINDER_STYLE_JSON:" + json.dumps(payload))

try:
    main()
except Exception:
    traceback.print_exc()
    raise
"""


def test_styles(blinder_bin: str) -> None:
    if not os.path.isfile(blinder_bin):
        raise SystemExit(f"blinder binary not found: {blinder_bin}")
    if not os.path.isfile(os.path.join(MODULE_DIR, "stylize.py")):
        raise SystemExit(f"stylize.py not found in {MODULE_DIR}")
    root = tempfile.mkdtemp(prefix="blinder_style_")
    script_path = os.path.join(root, "run_style.py")
    source = INNER.replace("__MODULE__", repr(MODULE_DIR)).replace("__ROOT__", repr(root))
    with open(script_path, "w", encoding="utf-8") as handle:
        handle.write(textwrap.dedent(source).lstrip("\n"))
    proc = run_blinder(blinder_bin, script_path)
    if proc.returncode != 0:
        raise AssertionError(
            f"blinder exited {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    try:
        payload = extract_marker(proc.stdout)
    except Exception as exc:
        raise AssertionError(f"{exc}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}") from exc
    if os.path.realpath(payload["loaded_from"]) != os.path.realpath(os.path.join(MODULE_DIR, "stylize.py")):
        raise AssertionError(payload["loaded_from"])
    if payload["profiles"] != ["cel", "toon", "painterly", "ink"]:
        raise AssertionError(payload["profiles"])
    if payload["schema_profiles"] != payload["profiles"]:
        raise AssertionError(payload["schema_profiles"])
    if payload["palettes"] != payload["schema_palettes"]:
        raise AssertionError(payload["palettes"])
    if "watercolor" not in payload["palettes"] or "oil" not in payload["palettes"]:
        raise AssertionError(payload["palettes"])
    if payload["palette_cases"] != payload["palettes"]:
        raise AssertionError(payload["palette_cases"])
    if payload["limits_bands"] != [2, 8]:
        raise AssertionError(payload["limits_bands"])
    for label, message in payload["errors"].items():
        if not message:
            raise AssertionError(f"missing error for {label}")
    for label, message in payload["schema_errors"].items():
        if not message.startswith("StyleSchemaError:"):
            raise AssertionError(f"{label}: {message}")

    cases = payload["cases"]
    for key in ("cel_a", "cel_b", "cel_seed0", "painterly_a", "painterly_b", "painterly_seed1", "custom", "override", "ink", "toon"):
        assert_document(cases[key])
    if canonical(cases["cel_a"]) != canonical(cases["cel_b"]):
        raise AssertionError("same cel arguments wrote different documents")
    if open(cases["cel_a"]["files"]["texture"], "rb").read() != open(cases["cel_seed0"]["files"]["texture"], "rb").read():
        raise AssertionError("flat cel ramp changed with the seed")
    if canonical(cases["painterly_a"]) != canonical(cases["painterly_b"]):
        raise AssertionError("same painterly arguments wrote different documents")
    if cases["painterly_a"]["digests"]["texture"] == cases["painterly_seed1"]["digests"]["texture"]:
        raise AssertionError("painterly seed did not change the ramp")
    if cases["painterly_a"]["digests"]["shader"] != cases["painterly_seed1"]["digests"]["shader"]:
        raise AssertionError("painterly seed changed the shader")

    custom = cases["custom"]
    if custom["name"] != "CustomLook" or custom["palette_name"] is not None or custom["profile"] != "toon":
        raise AssertionError(custom["name"])
    if custom["bands_u8"] != [[0, 0, 0], [255, 0, 0], [255, 255, 255]]:
        raise AssertionError(custom["bands_u8"])
    if custom["parameters"]["local_color"] != [1.0, 0.0, 0.0]:
        raise AssertionError(custom["parameters"]["local_color"])
    if custom["parameters"]["albedo"] != [1.0, 1.0, 1.0]:
        raise AssertionError(custom["parameters"]["albedo"])

    tinted = cases["override"]
    if tinted["palette_name"] != "watercolor" or tinted["parameters"]["bands"] != 4 or tinted["parameters"]["rim"] != 0:
        raise AssertionError(tinted["parameters"])
    if tinted["parameters"]["albedo"] != [round(128 / 255.0, 6), 0.0, 0.0]:
        raise AssertionError(tinted["parameters"]["albedo"])
    if tinted["parameters"]["rim_color"] != [0.0, 1.0, 0.0] or tinted["parameters"]["highlight_color"] != [0.0, 0.0, 1.0]:
        raise AssertionError(tinted["parameters"])
    if tinted["parameters"]["highlight"] != 1:
        raise AssertionError(tinted["parameters"]["highlight"])

    if cases["cel_a"]["palette_name"] != "anime" or cases["painterly_a"]["palette_name"] != "oil":
        raise AssertionError("profile palette defaults drifted")
    if cases["ink"]["parameters"]["bands"] != 2 or cases["toon"]["parameters"]["wrap"] != 0.25:
        raise AssertionError("profile defaults drifted")
    if len(cases["cel_a"]["palette"]) != 4 or len(cases["cel_a"]["bands_u8"]) != 3:
        raise AssertionError("cel did not resample the anime palette into 3 bands")
    print("stylize_test ok")


def main() -> None:
    import sys

    if len(sys.argv) != 2:
        raise SystemExit(f"usage: {sys.argv[0]} /path/to/blinder")
    test_styles(sys.argv[1])


if __name__ == "__main__":
    main()
