#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Native camera and punctual-light edits, with a validator and a loader that do not use Blender."""

import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from agent_e2e_test import McpClient
from gltf_core_test import glb


def scene():
    data = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    lights = [
        {"name": "Sun", "type": "directional", "color": [1, 1, 1], "intensity": 1, "extras": {"sky": True}},
        {"name": "Bulb", "type": "point", "color": [1, 0.5, 0.25], "intensity": 4, "range": 8, "extras": {"watts": 9}},
        {"name": "Spot", "type": "spot", "color": [0.5, 0.5, 0.5], "intensity": 8, "range": 16,
         "spot": {"innerConeAngle": 0.1, "outerConeAngle": 0.8, "extras": {"gel": "ctb"}}, "extras": {"barn": 1}},
        {"name": "Fill", "type": "point", "color": [0.5, 0.5, 0.5], "intensity": 2, "range": 3, "extras": {"hold": True}},
    ]
    doc = {
        "asset": {"version": "2.0", "generator": "blinder-optics", "extras": {"unit": "m"}},
        "scene": 0,
        "scenes": [{"name": "Stage", "nodes": list(range(7)), "extras": {"room": "a"}}],
        "nodes": [
            {"name": "Prop", "mesh": 0, "extras": {"part": "prop"}},
            {"name": "Hero", "camera": 0, "extras": {"slot": "hero"}},
            {"name": "Map", "camera": 1},
            {"name": "Sun", "extensions": {"KHR_lights_punctual": {"light": 0}}},
            {"name": "Bulb", "extensions": {"KHR_lights_punctual": {"light": 1}}},
            {"name": "Spot", "extensions": {"KHR_lights_punctual": {"light": 2}}},
            {"name": "Fill", "extensions": {"KHR_lights_punctual": {"light": 3}}},
        ],
        "cameras": [
            {"name": "Hero", "type": "perspective", "extras": {"lens": "50mm"},
             "perspective": {"yfov": 1, "znear": 0.5, "zfar": 100, "aspectRatio": 1.5, "extras": {"note": "a"}}},
            {"name": "Map", "type": "orthographic", "extras": {"plan": True},
             "orthographic": {"xmag": 2, "ymag": 1, "znear": 1, "zfar": 80, "extras": {"sheet": 1}}},
        ],
        "materials": [{"name": "Clay", "extras": {"keep": True}, "pbrMetallicRoughness": {"roughnessFactor": 0.5}}],
        "meshes": [{"name": "Prop", "extras": {"lod": 0}, "primitives": [{"attributes": {"POSITION": 0}, "material": 0}]}],
        "extensionsUsed": ["KHR_lights_punctual"],
        "extensionsRequired": ["KHR_lights_punctual"],
        "extensions": {"KHR_lights_punctual": {"lights": lights}},
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
                       "min": [0, 0, 0], "max": [1, 1, 0]}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(data), "target": 34962}],
        "buffers": [{"byteLength": len(data)}],
    }
    return doc, data


def split(blob):
    size, = struct.unpack_from("<I", blob, 12)
    return json.loads(blob[20:20 + size]), blob[20 + size:]


def pointer(path):
    return {"channels": [{"sampler": 0, "target": {"path": "pointer", "extensions": {
        "KHR_animation_pointer": {"pointer": path}}}}], "samplers": [{"input": 0, "output": 1}]}


def test(client, root):
    doc, data = scene()
    payload = b"optics!!"
    source = root / "source.glb"
    raw = glb(doc, data, struct.pack("<I4s", len(payload), b"TEST") + payload)
    source.write_bytes(raw)
    output = root / "finish.glb"

    def call(tool, arguments):
        return client.call("tools/call", {"name": tool, "arguments": arguments})["result"]

    def must_reject(label, fragment, tool="blinder_derive_gltf", **arguments):
        result = call(tool, arguments)
        text = result["content"][0]["text"]
        assert result["isError"], (label, text)
        body = json.loads(text)
        assert body["code"] == -32602, (label, text)
        assert fragment in body["error"], (label, text)
        if "output" in arguments:
            assert not Path(arguments["output"]).exists(), label

    report = client.tool("blinder_inspect_gltf", {"filepath": str(source), "section": "lights", "start": 1, "limit": 1})[0]
    assert report["counts"]["lights"] == 4 and report["counts"]["cameras"] == 2
    assert report["page"] == {"section": "lights", "start": 1, "next": 2,
                              "entries": [doc["extensions"]["KHR_lights_punctual"]["lights"][1]]}
    assert "KHR_lights_punctual" not in report["opaque_to_editor"] and not report["animated_paths"]
    cameras = client.tool("blinder_inspect_gltf", {"filepath": str(source), "section": "cameras", "limit": 1})[0]
    assert cameras["page"]["next"] == 1 and cameras["page"]["entries"][0]["type"] == "perspective"
    empty = client.tool("blinder_inspect_gltf", {"filepath": str(source), "section": "lights", "start": 4, "limit": 2})[0]
    assert empty["page"]["entries"] == [] and empty["page"]["next"] is None
    for bad in ({"section": "light"}, {"section": "lights", "limit": 0}, {"section": "lights", "start": -1},
                {"section": "lights", "start": 5}, {"section": "lights", "limit": 129}):
        must_reject("page", "Invalid glTF table", "blinder_inspect_gltf", filepath=str(source), **bad)

    request = {"filepath": str(source), "output": str(output), "expected_sha256": report["sha256"], "strict": True}
    schema = [
        ("yfov zero", {"cameras": [{"index": 0, "perspective": {"yfov": 0}}]}, "greater than 0"),
        ("yfov text", {"cameras": [{"index": 0, "perspective": {"yfov": "wide"}}]}, "expected type"),
        ("perspective znear", {"cameras": [{"index": 0, "perspective": {"znear": 0}}]}, "greater than 0"),
        ("aspect", {"cameras": [{"index": 0, "perspective": {"aspectRatio": 0}}]}, "greater than 0"),
        ("color high", {"lights": [{"index": 0, "color": [1.0001, 0, 0]}]}, "above maximum"),
        ("color short", {"lights": [{"index": 0, "color": [1, 0]}]}, "minItems"),
        ("color negative", {"lights": [{"index": 1, "color": [-0.1, 0, 0]}]}, "below minimum"),
        ("intensity", {"lights": [{"index": 0, "intensity": -1}]}, "below minimum"),
        ("range zero", {"lights": [{"index": 1, "range": 0}]}, "greater than 0"),
        ("outer wide", {"lights": [{"index": 2, "spot": {"outerConeAngle": 2}}]}, "above maximum"),
        ("inner negative", {"lights": [{"index": 2, "spot": {"innerConeAngle": -0.01}}]}, "below minimum"),
        ("camera index", {"cameras": [{"index": -1, "perspective": {"yfov": 1}}]}, "below minimum"),
        ("light type", {"lights": [{"index": 0, "type": "point", "intensity": 1}]}, "unexpected properties"),
        ("camera name", {"cameras": [{"index": 0, "name": "Other", "perspective": {"yfov": 1}}]}, "unexpected properties"),
    ]
    merged = [
        ("both projections", {"cameras": [{"index": 0, "perspective": {"yfov": 0.5}, "orthographic": {"xmag": 1}}]},
         "only one projection"),
        ("empty perspective", {"cameras": [{"index": 0, "perspective": {}}]}, "at least one camera parameter"),
        ("index only", {"cameras": [{"index": 0}]}, "one perspective or orthographic"),
        ("ortho on perspective", {"cameras": [{"index": 0, "orthographic": {"xmag": 1}}]}, "cannot merge orthographic"),
        ("perspective on ortho", {"cameras": [{"index": 1, "perspective": {"yfov": 0.5}}]}, "cannot merge perspective"),
        ("znear crosses zfar", {"cameras": [{"index": 0, "perspective": {"znear": 100}}]}, "zfar must be greater"),
        ("zfar crosses znear", {"cameras": [{"index": 0, "perspective": {"zfar": 0.25}}]}, "zfar must be greater"),
        ("xmag zero", {"cameras": [{"index": 1, "orthographic": {"xmag": 0}}]}, "must not be zero"),
        ("ymag zero", {"cameras": [{"index": 1, "orthographic": {"ymag": 0}}]}, "must not be zero"),
        ("ortho znear", {"cameras": [{"index": 1, "orthographic": {"znear": 80}}]}, "zfar must be greater"),
        ("missing camera", {"cameras": [{"index": 9, "perspective": {"yfov": 0.5}}]}, "Missing camera"),
        ("inner above outer", {"lights": [{"index": 2, "spot": {"innerConeAngle": 0.9}}]}, "innerConeAngle must be less"),
        ("outer below inner", {"lights": [{"index": 2, "spot": {"outerConeAngle": 0.05}}]}, "innerConeAngle must be less"),
        ("empty spot", {"lights": [{"index": 2, "spot": {}}]}, "at least one spot angle"),
        ("range on sun", {"lights": [{"index": 0, "range": 4}]}, "cannot define range"),
        ("spot on point", {"lights": [{"index": 1, "spot": {"outerConeAngle": 0.4}}]}, "cannot define spot"),
        ("spot on sun", {"lights": [{"index": 0, "spot": {"innerConeAngle": 0.1}}]}, "cannot define spot"),
        ("missing light", {"lights": [{"index": 9, "intensity": 1}]}, "Missing light"),
        ("light index only", {"lights": [{"index": 0}]}, "Missing changes"),
        ("duplicate yfov", {"cameras": [{"index": 0, "perspective": {"yfov": 0.4}},
                                        {"index": 0, "perspective": {"yfov": 0.6}}]}, "Duplicate edit"),
    ]
    for label, change, fragment in (*schema, *merged):
        must_reject(label, fragment, **request, **change)
    must_reject("no edit", "Specify a transform", **{k: request[k] for k in ("filepath", "output", "expected_sha256")})
    assert source.read_bytes() == raw

    cameras_edit = [
        {"index": 0, "perspective": {"yfov": 0.5, "znear": 0.25}},
        {"index": 1, "orthographic": {"xmag": 2.5, "ymag": 4, "znear": 0, "zfar": 64}},
    ]
    lights_edit = [
        {"index": 0, "intensity": 3.5, "color": [1, 0.5, 0.25]},
        {"index": 1, "intensity": 12, "range": 4.5, "color": [0, 0.5, 1]},
        {"index": 2, "intensity": 16, "range": 9, "color": [1, 0.5, 0.25],
         "spot": {"innerConeAngle": 0.25, "outerConeAngle": 0.5}},
    ]
    result = client.tool("blinder_derive_gltf", {**request, "cameras": cameras_edit, "lights": lights_edit})[0]
    assert result["cameras_changed"] == [0, 1] and result["lights_changed"] == [0, 1, 2]
    assert result["opaque_to_editor"] == [] and result["edited_properties"] == [
        "/cameras/0/perspective/yfov", "/cameras/0/perspective/znear",
        "/cameras/1/orthographic/xmag", "/cameras/1/orthographic/ymag",
        "/cameras/1/orthographic/zfar", "/cameras/1/orthographic/znear",
        "/extensions/KHR_lights_punctual/lights/0/color",
        "/extensions/KHR_lights_punctual/lights/0/intensity",
        "/extensions/KHR_lights_punctual/lights/1/color",
        "/extensions/KHR_lights_punctual/lights/1/intensity",
        "/extensions/KHR_lights_punctual/lights/1/range",
        "/extensions/KHR_lights_punctual/lights/2/color",
        "/extensions/KHR_lights_punctual/lights/2/intensity",
        "/extensions/KHR_lights_punctual/lights/2/range",
        "/extensions/KHR_lights_punctual/lights/2/spot/innerConeAngle",
        "/extensions/KHR_lights_punctual/lights/2/spot/outerConeAngle",
    ]
    assert source.read_bytes() == raw
    body, tail = split(output.read_bytes())
    doc["cameras"][0]["perspective"].update(yfov=0.5, znear=0.25)
    doc["cameras"][1]["orthographic"].update(xmag=2.5, ymag=4, znear=0, zfar=64)
    doc["extensions"]["KHR_lights_punctual"]["lights"][0].update(intensity=3.5, color=[1, 0.5, 0.25])
    doc["extensions"]["KHR_lights_punctual"]["lights"][1].update(intensity=12, range=4.5, color=[0, 0.5, 1])
    spot = doc["extensions"]["KHR_lights_punctual"]["lights"][2]
    spot.update(intensity=16, range=9, color=[1, 0.5, 0.25])
    spot["spot"].update(innerConeAngle=0.25, outerConeAngle=0.5)
    assert body == doc and tail == raw[20 + struct.unpack_from("<I", raw, 12)[0]:]
    paged = client.tool("blinder_inspect_gltf", {"filepath": str(output), "section": "lights", "start": 2, "limit": 2})[0]
    assert paged["page"]["entries"] == doc["extensions"]["KHR_lights_punctual"]["lights"][2:4]
    assert paged["sha256"] == result["sha256"]

    def write(name, document, binary=b""):
        path = root / name
        path.write_bytes(glb(document, binary))
        return path

    animated = json.loads(json.dumps(scene()[0]))
    animated["extensionsUsed"].append("KHR_animation_pointer")
    animated["animations"] = [
        pointer("/cameras/0/perspective/yfov"),
        pointer("/cameras/1/orthographic"),
        pointer("/extensions/KHR_lights_punctual/lights/0"),
        pointer("/extensions/KHR_lights_punctual/lights/1/color/1"),
        pointer("/extensions/KHR_lights_punctual/lights/2/spot/outerConeAngle"),
        pointer("/extensions/KHR_lights_punctual/lights/2/spot.innerConeAngle"),
    ]
    motion = write("motion.glb", animated)
    motion_out = root / "motion-edit.glb"
    motion_args = {"filepath": str(motion), "output": str(motion_out), "strict": True,
                   "expected_sha256": client.tool("blinder_inspect_gltf", {"filepath": str(motion)})[0]["sha256"]}
    listed = client.tool("blinder_inspect_gltf", {"filepath": str(motion)})[0]["animated_paths"]
    assert "/cameras/1/orthographic" in listed
    assert "/extensions/KHR_lights_punctual/lights/2/spot.innerConeAngle" in listed
    for label, change, fragment in (
        ("animated yfov", {"cameras": [{"index": 0, "perspective": {"yfov": 0.4}}]}, "Animation controls"),
        ("animated parent", {"cameras": [{"index": 1, "orthographic": {"xmag": 3}}]}, "Animation controls"),
        ("animated light", {"lights": [{"index": 0, "intensity": 2}]}, "Animation controls"),
        ("animated channel", {"lights": [{"index": 1, "color": [0, 0.25, 1]}]}, "Animation controls"),
        ("animated outer", {"lights": [{"index": 2, "spot": {"outerConeAngle": 0.4}}]}, "Animation controls"),
        ("dotted inner", {"lights": [{"index": 2, "spot": {"innerConeAngle": 0.2}}]}, "Animation controls"),
    ):
        must_reject(label, fragment, **motion_args, **change)
    client.tool("blinder_derive_gltf", {**motion_args, "cameras": [{"index": 0, "perspective": {"znear": 0.25}}],
                                         "lights": [{"index": 2, "intensity": 10}]})
    moved, _ = split(motion_out.read_bytes())
    assert moved["cameras"][0]["perspective"]["yfov"] == 1
    assert moved["cameras"][0]["perspective"]["znear"] == 0.25
    assert moved["extensions"]["KHR_lights_punctual"]["lights"][2]["spot"]["innerConeAngle"] == 0.1
    assert moved["extensions"]["KHR_lights_punctual"]["lights"][2]["intensity"] == 10
    assert moved["animations"] == animated["animations"]

    blocked = json.loads(json.dumps(scene()[0]))
    blocked["extensionsUsed"] = ["KHR_lights_punctual", "VENDOR_optics"]
    blocked["extensions"]["VENDOR_optics"] = {"order": [2, 0, 1]}
    vendor = write("vendor.glb", blocked)
    vendor_hash = client.tool("blinder_inspect_gltf", {"filepath": str(vendor)})[0]
    assert vendor_hash["opaque_to_editor"] == ["VENDOR_optics"]
    vendor_out = root / "vendor-edit.glb"
    vendor_args = {"filepath": str(vendor), "output": str(vendor_out), "expected_sha256": vendor_hash["sha256"],
                   "cameras": [{"index": 0, "perspective": {"aspectRatio": 2}}]}
    must_reject("strict vendor", "Opaque extensions", **vendor_args, strict=True)
    client.tool("blinder_derive_gltf", vendor_args)
    kept, _ = split(vendor_out.read_bytes())
    assert kept["extensions"]["VENDOR_optics"] == {"order": [2, 0, 1]}
    assert kept["cameras"][0]["perspective"]["aspectRatio"] == 2
    assert kept["cameras"][0]["extras"] == {"lens": "50mm"}

    broken = json.loads(json.dumps(scene()[0]))
    broken["extensions"]["KHR_lights_punctual"]["lights"] = {"0": {}}
    bad = write("bad-lights.glb", broken)
    must_reject("lights shape", "must be an array", "blinder_inspect_gltf", filepath=str(bad), section="lights")
    bare = {"asset": {"version": "2.0"}, "cameras": [
        {"type": "perspective", "perspective": {"yfov": 1, "znear": 0.1}}]}
    bare_path = write("bare.glb", bare)
    assert client.tool("blinder_inspect_gltf", {"filepath": str(bare_path), "section": "lights"})[0]["counts"]["lights"] == 0
    must_reject("no lights", "Missing light", filepath=str(bare_path), output=str(root / "bare-out.glb"),
                expected_sha256=client.tool("blinder_inspect_gltf", {"filepath": str(bare_path)})[0]["sha256"],
                lights=[{"index": 0, "intensity": 1}])

    def odd(name, camera=None, light=None):
        body = {"asset": {"version": "2.0"}, "extensionsUsed": ["KHR_lights_punctual"],
                "extensions": {"KHR_lights_punctual": {"lights": [light or {"type": "point", "intensity": 1}]}}}
        if camera:
            body["cameras"] = [camera]
        path = write(name, body)
        digest = client.tool("blinder_inspect_gltf", {"filepath": str(path)})[0]["sha256"]
        return {"filepath": str(path), "output": str(root / (name + ".out.glb")), "expected_sha256": digest, "strict": True}

    must_reject("custom camera", "cannot merge perspective", **odd(
        "fisheye.glb", camera={"type": "fisheye", "perspective": {"yfov": 1, "znear": 0.1}}),
        cameras=[{"index": 0, "perspective": {"yfov": 0.5}}])
    must_reject("both stored", "both projections", **odd(
        "both.glb", camera={"type": "perspective", "perspective": {"yfov": 1, "znear": 0.1},
                            "orthographic": {"xmag": 1, "ymag": 1, "znear": 0.1, "zfar": 10}}),
        cameras=[{"index": 0, "perspective": {"yfov": 0.5}}])
    must_reject("missing znear", "requires znear", **odd(
        "noz.glb", camera={"type": "perspective", "perspective": {"yfov": 1}}),
        cameras=[{"index": 0, "perspective": {"yfov": 0.5}}])
    must_reject("area light", "Unsupported light type", **odd("area.glb", light={"type": "area", "intensity": 1}),
                lights=[{"index": 0, "intensity": 2}])
    must_reject("stored range", "cannot define range", **odd(
        "ranged.glb", light={"type": "directional", "intensity": 1, "range": 5}),
        lights=[{"index": 0, "intensity": 2}])
    must_reject("stored spot", "cannot define spot", **odd(
        "spotted.glb", light={"type": "point", "intensity": 1, "spot": {"outerConeAngle": 0.4}}),
        lights=[{"index": 0, "intensity": 2}])
    must_reject("spot object", "require a spot object", **odd("bare-spot.glb", light={"type": "spot", "intensity": 1}),
                lights=[{"index": 0, "intensity": 2}])
    must_reject("not an object", "Missing light", **odd("text.glb", light="lamp"),
                lights=[{"index": 0, "intensity": 1}])
    wide = odd("wide.glb", camera={"type": "perspective", "perspective": {"yfov": 1, "znear": 2, "zfar": 10}})
    must_reject("old znear", "zfar must be greater", **wide, cameras=[{"index": 0, "perspective": {"zfar": 1}}])
    client.tool("blinder_derive_gltf", {**wide, "output": str(root / "wide-ok.glb"),
                                         "cameras": [{"index": 0, "perspective": {"znear": 0.5, "zfar": 1}}]})
    revised, _ = split((root / "wide-ok.glb").read_bytes())
    assert revised["cameras"][0]["perspective"] == {"yfov": 1, "znear": 0.5, "zfar": 1}

    text_doc = {
        "asset": {"version": "2.0", "generator": "keep", "extras": {"sheet": 1}},
        "cameras": [{"name": "Hero", "type": "orthographic", "extras": {"plan": True},
                     "orthographic": {"xmag": 2, "ymag": 1, "znear": 0.2, "zfar": 10, "extras": {"edge": True}}}],
        "extensionsUsed": ["KHR_lights_punctual"],
        "extensions": {"KHR_lights_punctual": {"lights": [
            {"name": "Sun", "type": "directional", "intensity": 1, "extras": {"sky": True}}]}},
    }
    text, text_out = root / "optics.gltf", root / "optics-edit.gltf"
    original_text = json.dumps(text_doc, indent=2) + "\n"
    text.write_text(original_text)
    text_hash = client.tool("blinder_inspect_gltf", {"filepath": str(text)})[0]["sha256"]
    text_args = {"filepath": str(text), "output": str(text_out), "expected_sha256": text_hash, "strict": True}
    client.tool("blinder_derive_gltf", {**text_args, "cameras": [{"index": 0, "orthographic": {"xmag": -2}}],
                                         "lights": [{"index": 0, "intensity": 4}]})
    assert text.read_text() == original_text
    edited = json.loads(text_out.read_text())
    text_doc["cameras"][0]["orthographic"]["xmag"] = -2
    text_doc["extensions"]["KHR_lights_punctual"]["lights"][0]["intensity"] = 4
    assert edited == text_doc
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        client = McpClient(options.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            path = test(client, Path(temp))
        finally:
            client.close()
        if options.consumers:
            subprocess.run(["node", Path(__file__).parent / "consumers/gltf_optics.mjs", path], check=True)
    print("glTF optics ok")
