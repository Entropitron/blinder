#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Native clips: reference math, material and morph playback, camera yfov and punctual lights.

Cubic KHR_animation_pointer checks use the exact interior extremum, not the keys alone.
"""

import argparse
import math
from pathlib import Path
import struct
import subprocess
import tempfile

from agent_e2e_test import McpClient
from gltf_core_test import glb, reject


def fixture():
    data = struct.pack("<27f", 0, 0, 0, 1, 0, 0, 0, 1, 0, *([0, 0, .5] * 3), *([.25, 0, 0] * 3))
    return glb({
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "Flag", "mesh": 0}],
        "meshes": [{"weights": [0, 0], "primitives": [{"attributes": {"POSITION": 0}, "material": 0,
                                                          "targets": [{"POSITION": 1}, {"POSITION": 2}]}]}],
        "materials": [{"name": "Silk", "pbrMetallicRoughness": {"roughnessFactor": .25}}],
        "accessors": [{"bufferView": i, "componentType": 5126, "type": "VEC3", "count": 3,
                       "min": lo, "max": hi} for i, (lo, hi) in enumerate([
                           ([0, 0, 0], [1, 1, 0]), ([0, 0, .5], [0, 0, .5]), ([.25, 0, 0], [.25, 0, 0])])],
        "bufferViews": [{"buffer": 0, "byteOffset": 36*i, "byteLength": 36, "target": 34962} for i in range(3)],
        "buffers": [{"byteLength": len(data)}],
    }, data)


def test(client, root):
    src, dst = root / "flag.glb", root / "change.glb"
    src.write_bytes(fixture())
    revision = client.tool("blinder_inspect_gltf", {"filepath": str(src)})[0]["sha256"]
    args = {"filepath": str(src), "output": str(dst), "expected_sha256": revision, "strict": True}
    material = "/materials/0/pbrMetallicRoughness/roughnessFactor"
    turn, shift, shape, size = ["/nodes/0/" + kind for kind in ("rotation", "translation", "weights", "scale")]
    zero = [0, 0, 0]
    channels = [
        {"path": turn, "times": [0, 2], "values": [[0, 0, 0, 1], [0, 0, -math.sqrt(.75), -.5]]},
        {"path": shape, "times": [0, 2], "values": [[0, 1], [1, 0]]},
        {"path": shift, "times": [0, 2], "interpolation": "CUBICSPLINE",
         "values": [zero, zero, [1, 0, 0], zero, [2, 0, 0], zero]},
        {"path": size, "times": [0, 1, 2], "interpolation": "STEP", "values": [[1]*3, [2]*3, [1]*3]},
        {"path": material, "times": [0, 2], "values": [[.25], [.75]]},
    ]
    for bad in ([channels[0]] * 2, [{**channels[1], "times": [1, 1+1e-10]}],
                [{**channels[2], "values": [zero, zero]}], [{**channels[0], "values": [[0]*4, [0]*4]}],
                [{**channels[4], "path": "/materials/0/emissiveFactor"}]):
        reject(client, "derive_gltf", **args, add_animation={"name": "Bad", "channels": bad})
        assert not dst.exists()
    result = client.tool("blinder_derive_gltf", {
        **args, "add_animation": {"name": "Change", "channels": channels},
    })[0]
    assert result["added_animation"] == 0 and src.read_bytes() == fixture()
    seconds = [-1] + [i / 8 for i in range(17)] + [3]
    request = {"filepath": str(dst), "animation": 0, "seconds": seconds}
    samples = client.tool("blinder_sample_gltf", request)[0]["channels"]
    for i, t in enumerate(seconds):
        u = max(0, min(1, t / 2))
        assert abs(samples[turn][i][2] - (math.sin(u * math.pi / 3) if u < 1 else -math.sqrt(.75))) < 1e-6
        assert samples[shape][i] == [u, 1-u]
        assert samples[size][i] == ([2]*3 if .5 <= u < 1 else [1]*3)
        assert samples[shift][i] == [2*u*(1 + u - u*u), 0, 0]
        assert samples[material][i] == [.25 + .5*u]
    assert client.tool("blinder_sample_gltf", {**request, "paths": [shape]})[0]["channels"] == {shape: samples[shape]}
    reject(client, "sample_gltf", **request, paths=["/nodes/5/scale"])
    reject(client, "derive_gltf", filepath=str(dst), expected_sha256=result["sha256"], output=str(root / "bad.glb"),
           materials=[{"index": 0, "roughnessFactor": .6}])
    return dst


def _optics_doc(nbytes):
    return {
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0, 1, 2, 3]}],
        "extensionsUsed": ["KHR_lights_punctual"],
        "extensions": {"KHR_lights_punctual": {"lights": [
            {"name": "Lamp", "type": "point", "color": [1, 1, 1], "intensity": 1},
            {"name": "Bare", "type": "directional"},
        ]}},
        "cameras": [
            {"name": "Eye", "type": "perspective", "perspective": {"yfov": 0.8, "znear": 0.1}},
            {"name": "Flat", "type": "orthographic",
             "orthographic": {"xmag": 1, "ymag": 1, "znear": 0.1, "zfar": 2}},
        ],
        "nodes": [
            {"name": "Eye", "camera": 0},
            {"name": "Flat", "camera": 1},
            {"name": "Lamp", "extensions": {"KHR_lights_punctual": {"light": 0}}},
            {"name": "Marker", "mesh": 0},
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
                       "min": [0, 0, 0], "max": [1, 1, 0]}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": nbytes, "target": 34962}],
        "buffers": [{"byteLength": nbytes}],
    }


def _blocked(client, args, text):
    result = client.call("tools/call", {"name": "blinder_derive_gltf", "arguments": args})["result"]
    message = result["content"][0]["text"]
    assert result["isError"] and text in message, message


def optics(client, root):
    src, dst = root / "optics.glb", root / "optics-change.glb"
    data = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    src.write_bytes(glb(_optics_doc(len(data)), data))
    revision = client.tool("blinder_inspect_gltf", {"filepath": str(src)})[0]["sha256"]
    yfov = "/cameras/0/perspective/yfov"
    color = "/extensions/KHR_lights_punctual/lights/0/color"
    intensity = "/extensions/KHR_lights_punctual/lights/0/intensity"
    channels = [
        {"path": yfov, "interpolation": "LINEAR", "times": [0, 2], "values": [[0.8], [1.2]]},
        {"path": color, "interpolation": "LINEAR", "times": [0, 2], "values": [[1, 1, 1], [0, 0.5, 1]]},
        {"path": intensity, "interpolation": "STEP", "times": [0, 1, 2], "values": [[1], [4], [1]]},
    ]
    args = {"filepath": str(src), "output": str(dst), "expected_sha256": revision, "strict": True}
    added = client.tool("blinder_derive_gltf", {**args, "add_animation": {"name": "Optics", "channels": channels}})[0]
    assert added["added_animation"] == 0 and src.read_bytes() == glb(_optics_doc(len(data)), data)
    seconds = [0, 0.5, 1, 1.5, 2]
    samples = client.tool("blinder_sample_gltf", {
        "filepath": str(dst), "animation": 0, "seconds": seconds, "paths": [yfov, color, intensity],
    })[0]["channels"]
    for i, t in enumerate(seconds):
        u = t / 2
        assert abs(samples[yfov][i][0] - (0.8 + 0.4 * u)) < 1e-5
        assert all(abs(a - b) < 1e-5 for a, b in zip(samples[color][i], [1 - u, 1 - 0.5 * u, 1]))
        assert samples[intensity][i] == [4 if 0.5 <= u < 1 else 1]
    span = {"times": [0, 1], "interpolation": "LINEAR"}
    refused = root / "optics-bad.glb"
    cases = (
        ({**span, "path": yfov, "values": [[0], [0.8]]}, "inside (0, pi)"),
        ({**span, "path": yfov, "values": [[0.8], [math.pi]]}, "inside (0, pi)"),
        ({**span, "path": yfov, "values": [[0.8], [-0.2]]}, "inside (0, pi)"),
        ({**span, "path": yfov, "values": [[0.8, 0.1], [1, 0.1]]}, "Invalid key shape"),
        ({**span, "path": "/cameras/1/perspective/yfov", "values": [[0.8], [1]]},
         "Author the property before animating it"),
        ({**span, "path": color, "values": [[1, 1, 1], [-0.01, 0, 1]]}, "Light color keys"),
        ({**span, "path": color, "values": [[1, 1, 1], [1.01, 0, 0]]}, "Light color keys"),
        ({**span, "path": "/extensions/KHR_lights_punctual/lights/1/color", "values": [[1, 1, 1], [0, 0, 0]]},
         "Author the property before animating it"),
        ({**span, "path": "/extensions/KHR_lights_punctual/lights/1/intensity", "values": [[1], [2]]},
         "Author the property before animating it"),
        ({"path": intensity, "interpolation": "STEP", "times": [0, 1], "values": [[1], [-0.01]]}, "nonnegative"),
        ({**span, "path": "/cameras/0/perspective/znear", "values": [[0.1], [0.2]]}, "Unsupported animation property"),
        ({**span, "path": "/extensions/KHR_lights_punctual/lights/4/intensity", "values": [[1], [2]]},
         "Missing KHR_lights_punctual lights[4]"),
    )
    for channel, text in cases:
        _blocked(client, {**args, "output": str(refused),
                          "add_animation": {"name": "Bad", "channels": [channel]}}, text)
        assert not refused.exists()
    shaped = _optics_doc(len(data))
    shaped["cameras"][0]["perspective"]["yfov"] = [0.8]
    shaped["extensions"]["KHR_lights_punctual"]["lights"][0]["color"] = [1, 1]
    shaped["extensions"]["KHR_lights_punctual"]["lights"][0]["intensity"] = [1]
    bad_src = root / "optics-shape.glb"
    bad_src.write_bytes(glb(shaped, data))
    bad_rev = client.tool("blinder_inspect_gltf", {"filepath": str(bad_src)})[0]["sha256"]
    bad_args = {"filepath": str(bad_src), "output": str(refused), "expected_sha256": bad_rev}
    for path, text in (
            (yfov, "Incorrect perspective yfov shape"),
            (color, "Incorrect light color shape"),
            (intensity, "Incorrect light intensity shape"),
    ):
        _blocked(client, {**bad_args, "add_animation": {"name": "Bad", "channels": [
            {**span, "path": path, "values": [[0.5], [0.6]] if path != color else [[1, 1, 1], [0, 0, 0]]},
        ]}}, text)
    return dst


def _channel(path, times, *keys):
    return {"path": path, "interpolation": "CUBICSPLINE", "times": times,
            "values": [row for key in keys for row in key]}


def _hermite(p0, p1, m0, m1, u):
    return ((2*u**3 - 3*u**2 + 1)*p0 + (u**3 - 2*u**2 + u)*m0
            + (-2*u**3 + 3*u**2)*p1 + (u**3 - u**2)*m1)


def cubic_pointer(client, root):
    """Off-midpoint overshoot, segment duration, a bound touch, and unused tangents."""
    src, dst = root / "cubic.glb", root / "cubic-change.glb"
    data = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    doc = _optics_doc(len(data))
    # Like the second light in _optics_doc, this camera has no referring node.
    doc["cameras"].append({**doc["cameras"][0], "name": "Spare"})
    doc["materials"] = [{"name": "Paint", "alphaMode": "BLEND", "emissiveFactor": [0, 0, 0], "pbrMetallicRoughness": {
        "baseColorFactor": [1, 1, 1, 1], "metallicFactor": 0, "roughnessFactor": .25}}]
    doc["meshes"][0]["primitives"][0]["material"] = 0
    raw = glb(doc, data)
    src.write_bytes(raw)
    revision = client.tool("blinder_inspect_gltf", {"filepath": str(src)})[0]["sha256"]
    args = {"filepath": str(src), "output": str(dst), "expected_sha256": revision}
    rough = "/materials/0/pbrMetallicRoughness/roughnessFactor"
    metal = "/materials/0/pbrMetallicRoughness/metallicFactor"
    emissive = "/materials/0/emissiveFactor"
    yfov = "/cameras/0/perspective/yfov"
    color = "/extensions/KHR_lights_punctual/lights/0/color"
    intensity = "/extensions/KHR_lights_punctual/lights/0/intensity"
    # Keys and the u=1/2 sample stay inside the legal interval. The turning point is near u=1/3.
    flat = (([0], [.25], [6]), ([0], [.25], [0]))
    refused = root / "cubic-bad.glb"
    rejected = (
        _channel(rough, [0, 1], *flat),
        # The second segment peaks in its right half, not at a key.
        _channel(rough, [0, 1, 2], ([0], [.25], [0]), ([0], [.25], [0]), ([-6], [.25], [0])),
        # A linear derivative with an out-of-range peak at exactly 1/2.
        _channel(rough, [0, 1], ([0], [.25], [4]), ([-4], [.25], [0])),
        _channel(metal, [0, 2], ([0], [.25], [3]), ([0], [.25], [0])),
        _channel(color, [0, 1], ([0, 0, 0], [.25, .5, .5], [6, 0, 0]), ([0, 0, 0], [.25, .5, .5], [0, 0, 0])),
        _channel(intensity, [0, 1], ([0], [.5], [-4]), ([0], [.5], [0])),
        _channel(yfov, [0, 1], ([0], [1], [16]), ([0], [1], [0])),
    )
    for bad in rejected:
        _blocked(client, {**args, "output": str(refused),
                          "add_animation": {"name": "Bad", "channels": [bad]}}, "Cubic overshoot")
        assert not refused.exists()
    # Duration 1/2 keeps the same 6/s slope inside the range. Endpoint tangents are not part of the curve.
    play = _channel(rough, [0, 2], ([0], [.25], [.125]), ([-.125], [.75], [0]))
    # Holds at both ends. Duplicating either key WITH its live slope bends the hold.
    short = _channel(metal, [.25, .75], ([100], [.25], [6]), ([-1], [.25], [-100]))
    touch = _channel(emissive, [0, 1],
                     ([1000, -1000, 1000], [.25, .25, .25], [5.0625, 0, 0]),
                     ([0, 0, 0], [.25, .25, .25], [-1000, 1000, -1000]))
    tint = _channel("/materials/0/pbrMetallicRoughness/baseColorFactor", [0, 2],
                    ([0]*4, [.25, .5, .75, .5], [.25, -.5, 0, .25]),
                    ([0, .25, -.25, -.5], [.75, .5, .25, .5], [0]*4))
    rgb = _channel(color, [0, 2], ([0]*3, [.5]*3, [.5, 0, -.5]), ([0, -.25, .25], [.5]*3, [0]*3))
    power = _channel(intensity, [0, 2], ([0], [10], [8]), ([-5], [2], [0]))
    # The 3.075 rad interior peak would clip at the native 1 mm focal-length
    # floor if the importer chose a sensor using only the stored keys.
    zoom = _channel(yfov, [0, .5, 2], ([0], [.8], [2]), ([.5], [2.85], [.6]), ([-.6], [2.85], [0]))
    added = client.tool("blinder_derive_gltf", {
        **args, "add_animation": {"name": "Cubic", "channels": [play, short, touch, tint, rgb, power, zoom]},
    })[0]
    assert added["added_animation"] == 0 and src.read_bytes() == raw
    seconds = [0, .5, 1, 1.5, 2]
    samples = client.tool("blinder_sample_gltf", {
        "filepath": str(dst), "animation": 0, "seconds": seconds + [1/3], "paths": [rough, emissive],
    })[0]["channels"]
    for i, t in enumerate(seconds):
        assert abs(samples[rough][i][0] - _hermite(.25, .75, .25, -.25, t / 2)) < 1e-5
    peak = samples[emissive][-1]
    assert abs(peak[0] - 1) < 1e-5 and all(abs(v - .25) < 1e-5 for v in peak[1:])
    return dst


def check_pointer_import(binary, path, cubic):
    """Compare actual animated inputs to native-file samples, not imported keyframes."""
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        seconds = [i / 48 for i in range(97)]
        source = client.tool("blinder_sample_gltf", {
            "filepath": str(path), "animation": 0, "seconds": seconds,
        })[0]["channels"]
        setup = client.tool("blinder_run_python", {"code": """
render = blinder.context.scene.render
render.fps, render.fps_base = 30, 1.001
"""})[0]
        assert setup["ok"], setup
        report = client.tool("blinder_import_asset", {"filepath": str(path)})[0]
        assert report["imported_count"] == 4
        payload = client.tool("blinder_run_python", {"code": """
import math
scene = blinder.context.scene
lamp = blinder.data.lights["Lamp"]
eye = blinder.data.cameras["Eye"]
paint = blinder.data.materials.get("Paint")
if paint:
    sockets = paint.node_tree.nodes["Principled BSDF"].inputs
result = []
for i in range(97):
    frame = i * scene.render.fps / (48 * scene.render.fps_base)
    scene.frame_set(int(frame), subframe=frame % 1)
    # Point intensity in candela, not directional illuminance in lux.
    row = [eye.angle_y, lamp.energy * 683 / (4 * math.pi), *lamp.color]
    if paint:
        row.extend([sockets["Roughness"].default_value, sockets["Metallic"].default_value,
                    *sockets["Emission Color"].default_value[:3], *sockets["Base Color"].default_value[:3],
                    sockets["Alpha"].default_value])
    result.append(row)
"""})[0]
        assert payload["ok"], payload
        values = {key.rsplit("/", 1)[1]: samples for key, samples in source.items()}
        fields = ["yfov", "intensity", "color"]
        if cubic:
            fields.extend(["roughnessFactor", "metallicFactor", "emissiveFactor", "baseColorFactor"])
        errors = []
        for i, row in enumerate(payload["result"]):
            expected = [x for key in fields for x in values[key][i]]
            errors.append(max(abs(x-y) for x, y in zip(expected, row, strict=True)))
        assert len(errors) == len(seconds) and max(errors) < 1e-5, (path, max(errors), errors.index(max(errors)))
        print(path.name, "97 imported states, max absolute error", max(errors))
    finally:
        client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        client = McpClient(args.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            root = Path(tmp)
            path = test(client, root)
            optics_path = optics(client, root)
            cubic_path = cubic_pointer(client, root)
        finally:
            client.close()
        check_pointer_import(args.binary, optics_path, False)
        check_pointer_import(args.binary, cubic_path, True)
        if args.consumers:
            node = Path(__file__).parent / "consumers/gltf_animation.mjs"
            subprocess.run(["node", node, path], check=True)
            subprocess.run(["node", node, optics_path], check=True)
            subprocess.run(["node", node, cubic_path], check=True)
    print("glTF clip ok")
