#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""KHR_texture_transform edits on existing core PBR textures, without Blender."""

import argparse
from copy import deepcopy
import json
import math
from pathlib import Path
import struct
import subprocess
import tempfile

from agent_e2e_test import McpClient
from gltf_core_test import glb

EXTENSION = "KHR_texture_transform"
PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1Pe"
       "AAAADElEQVR4nGNoaPgPAAODAgAApfuJAAAAAElFTkSuQmCC")
BASE = {"offset": [0.25, -0.5], "rotation": math.pi / 5, "scale": [-1.5, 0.5], "texCoord": 1}
METAL = {"scale": [1, -1]}
NORMAL = {"rotation": -0.3}
OCCLUSION = {"scale": [2, -0.25]}
EMISSIVE = {"offset": [0.125, 0.375], "scale": [-2, 3]}
EDIT = {
    "baseColorTexture": BASE,
    "metallicRoughnessTexture": METAL,
    "normalTexture": NORMAL,
    "occlusionTexture": OCCLUSION,
    "emissiveTexture": EMISSIVE,
}


def scene():
    data = bytearray()
    views, accessors = [], []

    def attribute(payload, kind, count, **extra):
        views.append({"buffer": 0, "byteOffset": len(data), "byteLength": len(payload), "target": 34962})
        accessors.append({"bufferView": len(accessors), "componentType": 5126, "count": count, "type": kind, **extra})
        data.extend(payload)
        return len(accessors) - 1

    attributes = {
        "POSITION": attribute(struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0), "VEC3", 3,
                              min=[0, 0, 0], max=[1, 1, 0]),
        "NORMAL": attribute(struct.pack("<9f", 0, 0, 1, 0, 0, 1, 0, 0, 1), "VEC3", 3,
                            min=[0, 0, 1], max=[0, 0, 1]),
        "TANGENT": attribute(struct.pack("<12f", 1, 0, 0, 1, 1, 0, 0, 1, 1, 0, 0, 1), "VEC4", 3,
                             min=[1, 0, 0, 1], max=[1, 0, 0, 1]),
        "TEXCOORD_0": attribute(struct.pack("<6f", 0, 0, 1, 0, 0, 1), "VEC2", 3, min=[0, 0], max=[1, 1]),
        "TEXCOORD_1": attribute(struct.pack("<6f", 0, 1, 1, 1, 0, 0), "VEC2", 3, min=[0, 0], max=[1, 1]),
    }
    info = {"sampler": 0, "source": 0, "extras": {"keep": "image"}}
    doc = {
        "asset": {"version": "2.0", "extras": {"unit": "m"}},
        "extensionsUsed": [EXTENSION],
        "scene": 0,
        "scenes": [{"nodes": [0], "extras": {"room": "a"}}],
        "nodes": [{"name": "Painted", "mesh": 0, "extras": {"part": "shell"}}],
        "materials": [{
            "name": "Paint",
            "extras": {"keep": "material"},
            "doubleSided": True,
            "alphaMode": "OPAQUE",
            "pbrMetallicRoughness": {
                "metallicFactor": 0, "roughnessFactor": 0.8,
                "baseColorTexture": {"index": 0, "texCoord": 0, "extras": {"keep": "base"}},
                "metallicRoughnessTexture": {"index": 1, "extras": {"keep": "metal"}},
            },
            "normalTexture": {"index": 2, "texCoord": 0, "scale": 2, "extras": {"keep": "normal"}},
            "occlusionTexture": {
                "index": 3, "strength": 0.25, "extras": {"keep": "occlusion"},
                "extensions": {EXTENSION: {"offset": [0.1, 0.2], "extras": {"lot": 4}, "vendor": "stay"}},
            },
            "emissiveTexture": {"index": 4, "extras": {"keep": "emissive"}},
        }],
        "meshes": [{"name": "Painted", "extras": {"lod": 0}, "primitives": [
            {"attributes": attributes, "material": 0}]}],
        "textures": [{**info, "name": name} for name in ("base", "metal", "normal", "occlusion", "emissive")],
        "images": [{"uri": PNG, "extras": {"pixel": 1}}],
        "samplers": [{"wrapS": 33071, "wrapT": 33071}],
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(data)}],
    }
    return doc, bytes(data)


def edited(doc):
    """The document the editor must produce, including every untouched field."""
    doc = deepcopy(doc)
    material = doc["materials"][0]
    slots = {
        "baseColorTexture": material["pbrMetallicRoughness"]["baseColorTexture"],
        "metallicRoughnessTexture": material["pbrMetallicRoughness"]["metallicRoughnessTexture"],
        "normalTexture": material["normalTexture"],
        "occlusionTexture": material["occlusionTexture"],
        "emissiveTexture": material["emissiveTexture"],
    }
    for name, fields in EDIT.items():
        slots[name].setdefault("extensions", {}).setdefault(EXTENSION, {}).update(fields)
    doc["extensionsUsed"] = [EXTENSION]
    return doc


def split(blob):
    size, = struct.unpack_from("<I", blob, 12)
    return json.loads(blob[20:20 + size]), blob[20 + size:]


def pointer(path):
    return {"channels": [{"sampler": 0, "target": {"path": "pointer", "extensions": {
        "KHR_animation_pointer": {"pointer": path}}}}], "samplers": [{"input": 0, "output": 1}]}


def test(client, root):
    doc, data = scene()
    payload = b"uv-keep!"
    source = root / "source.glb"
    raw = glb(doc, data, struct.pack("<I4s", len(payload), b"TEST") + payload)
    source.write_bytes(raw)
    output = root / "finish.glb"
    report = client.tool("blinder_inspect_gltf", {"filepath": str(source)})[0]
    assert report["extensions_used"] == [EXTENSION] and report["opaque_to_editor"] == []
    request = {"filepath": str(source), "output": str(output), "expected_sha256": report["sha256"], "strict": True}

    def must_reject(label, fragment, **arguments):
        result = client.call("tools/call", {"name": "blinder_derive_gltf", "arguments": arguments})["result"]
        text = result["content"][0]["text"]
        assert result["isError"], (label, text)
        body = json.loads(text)
        assert body["code"] == -32602, (label, text)
        assert fragment in body["error"], (label, text)
        if "output" in arguments:
            assert not Path(arguments["output"]).exists(), label

    base = "/materials/0/pbrMetallicRoughness/baseColorTexture/extensions/" + EXTENSION
    schema = [
        ("unknown slot", {"clearcoatTexture": {"scale": [1, 1]}}, "clearcoatTexture"),
        ("short offset", {"baseColorTexture": {"offset": [0.2]}}, "minItems"),
        ("long scale", {"baseColorTexture": {"scale": [1, 2, 3]}}, "maxItems"),
        ("bool scale", {"baseColorTexture": {"scale": [True, 1]}}, "expected type"),
        ("text rotation", {"normalTexture": {"rotation": "cw"}}, "expected type"),
        ("negative texCoord", {"baseColorTexture": {"texCoord": -1}}, "below minimum"),
        ("fractional texCoord", {"baseColorTexture": {"texCoord": 1.5}}, "expected type"),
        ("bool texCoord", {"emissiveTexture": {"texCoord": True}}, "expected type"),
    ]
    for label, transforms, fragment in schema:
        must_reject(label, fragment, **request, materials=[{"index": 0, "texture_transforms": transforms}])
    must_reject("empty map", "at least one KHR_texture_transform field", **request,
                materials=[{"index": 0, "texture_transforms": {}}])
    must_reject("empty slot", "at least one KHR_texture_transform field", **request,
                materials=[{"index": 0, "texture_transforms": {"baseColorTexture": {}}}])
    must_reject("missing set", "TEXCOORD_2 is missing", **request, materials=[{
        "index": 0, "texture_transforms": {"baseColorTexture": {"texCoord": 2}}}])
    must_reject("duplicate", "Duplicate edit", **request, materials=[
        {"index": 0, "texture_transforms": {"emissiveTexture": {"offset": [0, 0]}}},
        {"index": 0, "texture_transforms": {"emissiveTexture": {"offset": [1, 1]}}},
    ])
    assert source.read_bytes() == raw

    def write(name, document):
        path = root / name
        path.write_bytes(glb(document, data))
        return path

    invalid = deepcopy(doc)
    invalid["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_1"] = 0
    invalid_path = write("invalid-uv.glb", invalid)
    invalid_hash = client.tool("blinder_inspect_gltf", {"filepath": str(invalid_path)})[0]["sha256"]
    must_reject("wrong UV shape", "TEXCOORD_1 must be a VEC2",
                filepath=str(invalid_path), output=str(root / "invalid-out.glb"), expected_sha256=invalid_hash,
                strict=True, materials=[{"index": 0, "texture_transforms": {"baseColorTexture": {"texCoord": 1}}}])

    bare = deepcopy(doc)
    del bare["materials"][0]["emissiveTexture"]
    bare_path = write("bare.glb", bare)
    bare_hash = client.tool("blinder_inspect_gltf", {"filepath": str(bare_path)})[0]["sha256"]
    must_reject("missing slot", "emissiveTexture is not an existing textureInfo",
                filepath=str(bare_path), output=str(root / "bare-out.glb"), expected_sha256=bare_hash,
                strict=True, materials=[{"index": 0, "texture_transforms": {"emissiveTexture": EMISSIVE}}])

    spare = deepcopy(doc)
    spare["materials"].append({"name": "Spare", "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}})
    spare_path = write("spare.glb", spare)
    spare_hash = client.tool("blinder_inspect_gltf", {"filepath": str(spare_path)})[0]["sha256"]
    must_reject("unused texCoord", "needs a primitive that uses material 1",
                filepath=str(spare_path), output=str(root / "spare-out.glb"), expected_sha256=spare_hash,
                strict=True, materials=[{"index": 1, "texture_transforms": {"baseColorTexture": {"texCoord": 0}}}])

    mapped = deepcopy(doc)
    mapped["meshes"][0]["primitives"].append({
        "attributes": {"POSITION": 0, "TEXCOORD_0": 3},
        "extensions": {"KHR_materials_variants": {"mappings": [{"material": 0, "variants": [0]}]}},
    })
    mapped_path = write("mapped.glb", mapped)
    mapped_hash = client.tool("blinder_inspect_gltf", {"filepath": str(mapped_path)})[0]["sha256"]
    must_reject("variant set", "TEXCOORD_1 is missing",
                filepath=str(mapped_path), output=str(root / "mapped-out.glb"), expected_sha256=mapped_hash,
                strict=True, materials=[{"index": 0, "texture_transforms": {"baseColorTexture": {"texCoord": 1}}}])

    broken = deepcopy(doc)
    broken["materials"][0]["occlusionTexture"]["extensions"][EXTENSION] = "nope"
    broken_path = write("broken.glb", broken)
    broken_hash = client.tool("blinder_inspect_gltf", {"filepath": str(broken_path)})[0]["sha256"]
    must_reject("broken object", "KHR_texture_transform must be an object",
                filepath=str(broken_path), output=str(root / "broken-out.glb"), expected_sha256=broken_hash,
                strict=True, materials=[{"index": 0, "texture_transforms": {"occlusionTexture": OCCLUSION}}])
    orphan = deepcopy(doc)
    orphan["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]["index"] = 9
    orphan_path = write("orphan.glb", orphan)
    orphan_hash = client.tool("blinder_inspect_gltf", {"filepath": str(orphan_path)})[0]["sha256"]
    must_reject("bad index", "outside the texture table",
                filepath=str(orphan_path), output=str(root / "orphan-out.glb"), expected_sha256=orphan_hash,
                strict=True, materials=[{"index": 0, "texture_transforms": {"baseColorTexture": {"offset": [0, 1]}}}])

    animated = deepcopy(doc)
    animated["extensionsUsed"] = ["KHR_animation_pointer"]
    animated["animations"] = [pointer(base + "/offset"), pointer(base)]
    motion = write("motion.glb", animated)
    motion_hash = client.tool("blinder_inspect_gltf", {"filepath": str(motion)})[0]["sha256"]
    motion_args = {"filepath": str(motion), "output": str(root / "motion-out.glb"),
                   "expected_sha256": motion_hash, "strict": True}
    must_reject("animated offset", "Animation controls", **motion_args, materials=[{
        "index": 0, "texture_transforms": {"baseColorTexture": {"offset": [0.5, 0.5]}}}])
    must_reject("animated parent", "Animation controls", **motion_args, materials=[{
        "index": 0, "texture_transforms": {"baseColorTexture": {"scale": [2, 2]}}}])
    # A sibling slot is not covered by the base-color pointer.
    client.tool("blinder_derive_gltf", {**motion_args, "output": str(root / "motion-ok.glb"), "materials": [{
        "index": 0, "texture_transforms": {"metallicRoughnessTexture": METAL}}]})
    moved, moved_tail = split((root / "motion-ok.glb").read_bytes())
    motion_raw = motion.read_bytes()
    assert moved["extensionsUsed"] == ["KHR_animation_pointer", EXTENSION]
    metal = moved["materials"][0]["pbrMetallicRoughness"]["metallicRoughnessTexture"]
    assert metal["extensions"][EXTENSION] == {"scale": [1.0, -1.0]}
    assert metal["extras"] == {"keep": "metal"}
    assert moved["animations"] == animated["animations"]
    assert moved_tail == motion_raw[20 + struct.unpack_from("<I", motion_raw, 12)[0]:]

    result = client.tool("blinder_derive_gltf", {**request, "materials": [
        {"index": 0, "texture_transforms": EDIT}]})[0]
    assert result["materials_changed"] == [0] and result["opaque_to_editor"] == []
    assert result["edited_properties"] == [
        "/materials/0/emissiveTexture/extensions/KHR_texture_transform/offset",
        "/materials/0/emissiveTexture/extensions/KHR_texture_transform/scale",
        "/materials/0/normalTexture/extensions/KHR_texture_transform/rotation",
        "/materials/0/occlusionTexture/extensions/KHR_texture_transform/scale",
        "/materials/0/pbrMetallicRoughness/baseColorTexture/extensions/KHR_texture_transform/offset",
        "/materials/0/pbrMetallicRoughness/baseColorTexture/extensions/KHR_texture_transform/rotation",
        "/materials/0/pbrMetallicRoughness/baseColorTexture/extensions/KHR_texture_transform/scale",
        "/materials/0/pbrMetallicRoughness/baseColorTexture/extensions/KHR_texture_transform/texCoord",
        "/materials/0/pbrMetallicRoughness/metallicRoughnessTexture/extensions/KHR_texture_transform/scale",
    ]
    assert source.read_bytes() == raw
    body, tail = split(output.read_bytes())
    assert body == edited(doc)
    assert tail == raw[20 + struct.unpack_from("<I", raw, 12)[0]:]
    paint = body["materials"][0]
    assert "extensionsRequired" not in body
    assert paint["normalTexture"]["scale"] == 2 and paint["normalTexture"]["texCoord"] == 0
    assert paint["occlusionTexture"]["strength"] == 0.25
    assert paint["occlusionTexture"]["extensions"][EXTENSION]["vendor"] == "stay"
    assert paint["occlusionTexture"]["extensions"][EXTENSION]["extras"] == {"lot": 4}
    assert set(paint["pbrMetallicRoughness"]["metallicRoughnessTexture"]["extensions"][EXTENSION]) == {"scale"}
    checked = client.tool("blinder_inspect_gltf", {"filepath": str(output)})[0]
    assert checked["extensions_used"] == [EXTENSION] and checked["opaque_to_editor"] == []
    assert checked["sha256"] == result["sha256"]

    # A second merge writes one new scale and does not repeat extensionsUsed.
    again = root / "again.glb"
    client.tool("blinder_derive_gltf", {
        "filepath": str(output), "output": str(again), "expected_sha256": checked["sha256"], "strict": True,
        "materials": [{"index": 0, "texture_transforms": {"metallicRoughnessTexture": {"scale": [-4, 0.5]}}}],
    })
    revised, revised_tail = split(again.read_bytes())
    assert revised["extensionsUsed"] == [EXTENSION]
    assert revised["materials"][0]["pbrMetallicRoughness"]["metallicRoughnessTexture"]["extensions"][EXTENSION] == {
        "scale": [-4.0, 0.5]}
    assert revised["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]["extensions"][EXTENSION]["texCoord"] == 1
    assert revised_tail == tail

    separate = root / "source.gltf"
    (root / "mesh.bin").write_bytes(data)
    external = deepcopy(doc)
    external["buffers"][0]["uri"] = "mesh.bin"
    separate.write_text(json.dumps(external))
    listed = client.tool("blinder_inspect_gltf", {"filepath": str(separate), "resources": True})[0]
    assert set(listed["resource_sha256"]) == {"mesh.bin"}
    gltf_out = root / "finish.gltf"
    must_reject("stale buffer", "dependencies changed", filepath=str(separate), output=str(gltf_out),
                expected_sha256=listed["sha256"], strict=True,
                expected_resources={"mesh.bin": "0" * 64},
                materials=[{"index": 0, "texture_transforms": EDIT}])
    gltf_result = client.tool("blinder_derive_gltf", {
        "filepath": str(separate), "output": str(gltf_out), "expected_sha256": listed["sha256"], "strict": True,
        "expected_resources": listed["resource_sha256"],
        "materials": [{"index": 0, "texture_transforms": EDIT}],
    })[0]
    written = json.loads(gltf_out.read_text())
    expect = edited(doc)
    expect["buffers"][0]["uri"] = "mesh.bin"
    assert written == expect
    assert (root / "mesh.bin").read_bytes() == data
    assert gltf_result["edited_properties"] == result["edited_properties"]

    vendor = deepcopy(doc)
    del vendor["materials"][0]["occlusionTexture"]["extensions"]
    vendor["extensionsUsed"] = ["VENDOR_note"]
    vendor["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]["extensions"] = {"VENDOR_note": {"id": 7}}
    vendor_path = write("vendor.glb", vendor)
    vendor_info = client.tool("blinder_inspect_gltf", {"filepath": str(vendor_path)})[0]
    assert vendor_info["opaque_to_editor"] == ["VENDOR_note"]
    vendor_args = {"filepath": str(vendor_path), "output": str(root / "vendor-out.glb"),
                   "expected_sha256": vendor_info["sha256"],
                   "materials": [{"index": 0, "texture_transforms": {"metallicRoughnessTexture": METAL}}]}
    must_reject("strict vendor", "Opaque extensions", **vendor_args, strict=True)
    client.tool("blinder_derive_gltf", vendor_args)
    kept, _ = split((root / "vendor-out.glb").read_bytes())
    base_info = kept["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]
    assert base_info["extensions"]["VENDOR_note"] == {"id": 7}
    assert base_info["extras"] == {"keep": "base"}
    assert kept["extensionsUsed"] == ["VENDOR_note", EXTENSION]
    assert kept["materials"][0]["pbrMetallicRoughness"]["metallicRoughnessTexture"]["extensions"][EXTENSION] == {
        "scale": [1.0, -1.0]}
    return output, gltf_out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        client = McpClient(options.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            paths = test(client, Path(temp))
        finally:
            client.close()
        if options.consumers:
            subprocess.run(["node", Path(__file__).parent / "consumers/gltf_texture_transform.mjs",
                            *paths], check=True)
