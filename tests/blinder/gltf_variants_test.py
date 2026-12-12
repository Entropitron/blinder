#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Add named KHR_materials_variants through blinder_derive_gltf without retargeting defaults."""

import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from agent_e2e_test import McpClient
from gltf_core_test import glb


EXT = "KHR_materials_variants"


def _triangle(nbytes):
    return {
        "asset": {"version": "2.0", "generator": "blinder-test"},
        "scene": 0, "scenes": [{"nodes": [0, 1, 2]}],
        "materials": [
            {"name": "Clay", "extras": {"role": "default"}, "pbrMetallicRoughness": {
                "baseColorFactor": [0.8, 0.2, 0.1, 1], "metallicFactor": 0, "roughnessFactor": 0.9}},
            {"name": "Metal", "pbrMetallicRoughness": {
                "baseColorFactor": [0.1, 0.2, 0.8, 1], "metallicFactor": 1, "roughnessFactor": 0.2}},
            {"name": "Night", "pbrMetallicRoughness": {
                "baseColorFactor": [0.05, 0.05, 0.05, 1], "metallicFactor": 0, "roughnessFactor": 0.4}},
            {"name": "Paint", "pbrMetallicRoughness": {
                "baseColorFactor": [0.2, 0.7, 0.2, 1], "metallicFactor": 0, "roughnessFactor": 0.5}},
        ],
        "meshes": [
            {"name": "Body", "extras": {"part": "body"}, "primitives": [
                {"attributes": {"POSITION": 0}, "material": 0, "extras": {"slot": "shell"},
                 "extensions": {EXT: {"mappings": [
                     {"variants": [0], "material": 1, "extras": {"bind": "worn-shell"}}]}}},
                {"attributes": {"POSITION": 0}, "material": 0, "extras": {"slot": "lid"}},
            ]},
            {"name": "Trim", "primitives": [{"attributes": {"POSITION": 0}, "material": 0}]},
            {"name": "Plain", "primitives": [
                {"attributes": {"POSITION": 0}, "material": 0, "extras": {"untouched": True}}]},
        ],
        "nodes": [{"name": "Body", "mesh": 0}, {"name": "Trim", "mesh": 1}, {"name": "Plain", "mesh": 2}],
        "extensionsUsed": [EXT],
        "extensions": {EXT: {
            "extras": {"source": "studio"},
            "variants": [{"name": "Worn", "extras": {"note": "keep"}}],
        }},
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
                       "min": [0, 0, 0], "max": [1, 1, 0]}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": nbytes, "target": 34962}],
        "buffers": [{"byteLength": nbytes}],
    }


def _plain(nbytes):
    doc = _triangle(nbytes)
    doc.pop("extensions")
    doc.pop("extensionsUsed")
    doc["scenes"] = [{"nodes": [0]}]
    doc["nodes"] = [{"name": "Body", "mesh": 0}]
    doc["meshes"] = [{"name": "Body", "primitives": [
        {"attributes": {"POSITION": 0}, "material": 0}]}]
    return doc


def _parts(path):
    raw = path.read_bytes()
    assert raw[:4] == b"glTF" and struct.unpack_from("<I", raw, 8)[0] == len(raw)
    offset, parts = 12, []
    while offset < len(raw):
        size, tag = struct.unpack_from("<I4s", raw, offset)
        parts.append((tag, raw[offset + 8:offset + 8 + size]))
        offset += 8 + size
    return json.loads(parts[0][1]), parts[1:]


def _mappings(primitive):
    return primitive.get("extensions", {}).get(EXT, {}).get("mappings", [])


def _bound(primitive):
    found = {}
    for mapping in _mappings(primitive):
        for index in mapping["variants"]:
            assert index not in found, mapping
            found[index] = mapping["material"]
    return found


def _expect(before, after, added):
    registry = after["extensions"][EXT]
    assert registry.get("extras") == before.get("extensions", {}).get(EXT, {}).get("extras")
    previous = before.get("extensions", {}).get(EXT, {}).get("variants", [])
    assert registry["variants"][:len(previous)] == previous
    names = [item["name"] for item in registry["variants"]]
    assert names[len(previous):] == [spec["name"] for spec in added]
    assert len(names) == len(set(names))
    for key in ("materials", "nodes", "accessors", "bufferViews", "buffers", "asset", "scene", "scenes"):
        assert after[key] == before[key], key
    if EXT in before.get("extensionsUsed", []):
        assert after["extensionsUsed"] == before["extensionsUsed"]
    else:
        assert after["extensionsUsed"] == [EXT]
    for mesh_index, (old_mesh, new_mesh) in enumerate(zip(before["meshes"], after["meshes"])):
        assert {k: v for k, v in new_mesh.items() if k != "primitives"} == {
            k: v for k, v in old_mesh.items() if k != "primitives"}
        for prim_index, (old, new) in enumerate(zip(old_mesh["primitives"], new_mesh["primitives"])):
            assert new["material"] == old["material"]
            assert new.get("extras") == old.get("extras")
            assert new["attributes"] == old["attributes"]
            for mapping in _mappings(old):
                assert mapping in _mappings(new)
            expected = _bound(old)
            for variant in added:
                for item in variant["bindings"]:
                    if (item["mesh"], item["primitive"]) == (mesh_index, prim_index):
                        expected[names.index(variant["name"])] = item["material"]
            assert _bound(new) == expected
            if not expected:
                assert new == old


def _derive(client, source, output, variants):
    inventory = client.tool("blinder_inspect_gltf", {"filepath": str(source), "resources": True})[0]
    original = source.read_bytes()
    args = {
        "filepath": str(source), "output": str(output), "expected_sha256": inventory["sha256"],
        "strict": True, "variants": variants,
    }
    if inventory.get("resource_sha256"):
        args["expected_resources"] = inventory["resource_sha256"]
    result = client.tool("blinder_derive_gltf", args)[0]
    assert source.read_bytes() == original
    assert result["authored_variants"] == [spec["name"] for spec in variants]
    assert result["variant_bindings"] == sum(len(item["bindings"]) for item in variants)


def _blocked(client, source, output, variants, token, **extra):
    digest = client.tool("blinder_inspect_gltf", {"filepath": str(source)})[0]["sha256"]
    result = client.call("tools/call", {"name": "blinder_derive_gltf", "arguments": {
        "filepath": str(source), "output": str(output), "expected_sha256": digest,
        "strict": True, "variants": variants, **extra,
    }})["result"]
    text = result["content"][0]["text"]
    assert result["isError"] and token in text and not output.exists(), text


def exercise(client, root):
    data = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    added = [
        {"name": "Day", "bindings": [
            {"mesh": 0, "primitive": 0, "material": 2},
            {"mesh": 0, "primitive": 1, "material": 3},
        ]},
        {"name": "Dusk", "bindings": [{"mesh": 1, "primitive": 0, "material": 2}]},
    ]
    glb_src, glb_out = root / "lamp.glb", root / "lamp-variants.glb"
    glb_src.write_bytes(glb(_triangle(len(data)), data))
    _derive(client, glb_src, glb_out, added)
    before, before_bin = _parts(glb_src)
    after, after_bin = _parts(glb_out)
    assert after_bin == before_bin
    _expect(before, after, added)

    gltf_src, gltf_out = root / "lamp.gltf", root / "lamp-variants.gltf"
    separate = _triangle(len(data))
    separate["buffers"][0]["uri"] = "mesh.bin"
    (root / "mesh.bin").write_bytes(data)
    gltf_src.write_text(json.dumps(separate))
    _derive(client, gltf_src, gltf_out, added)
    assert (root / "mesh.bin").read_bytes() == data
    _expect(json.loads(gltf_src.read_text()), json.loads(gltf_out.read_text()), added)

    fresh_src, fresh_out = root / "plain.glb", root / "plain-variants.glb"
    fresh_src.write_bytes(glb(_plain(len(data)), data))
    gloss = [{"name": "Gloss", "bindings": [{"mesh": 0, "primitive": 0, "material": 1}]}]
    _derive(client, fresh_src, fresh_out, gloss)
    fresh_before, fresh_bin = _parts(fresh_src)
    fresh_after, fresh_after_bin = _parts(fresh_out)
    assert fresh_after_bin == fresh_bin
    _expect(fresh_before, fresh_after, gloss)

    refused = root / "refused.glb"
    slot = [{"name": "Day", "bindings": [
        {"mesh": 0, "primitive": 0, "material": 2},
        {"mesh": 0, "primitive": 0, "material": 3},
    ]}]
    _blocked(client, glb_src, refused, [{"name": "Day", "bindings": added[0]["bindings"]},
                                        {"name": "Day", "bindings": added[1]["bindings"]}], "Day")
    _blocked(client, glb_src, refused, [{"name": "Worn", "bindings": added[1]["bindings"]}], "Worn")
    _blocked(client, glb_src, refused, slot, "primitive")
    _blocked(client, glb_src, refused,
             [{"name": "Missing", "bindings": [{"mesh": 0, "primitive": 0, "material": 9}]}], "material")
    _blocked(client, glb_src, refused, added, "Conflicting", variant="Worn")
    # A dangling index must not become valid by appending a new name to the table.
    malformed = root / "malformed.glb"
    for indices, token in (([1], "index"), ([0, 0], "Ambiguous"), ([False], "index")):
        doc = _triangle(len(data))
        _mappings(doc["meshes"][0]["primitives"][0])[0]["variants"] = indices
        malformed.write_bytes(glb(doc, data))
        _blocked(client, malformed, refused, added, token)
    return glb_out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        client = McpClient(args.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            derived = exercise(client, Path(tmp))
        finally:
            client.close()
        if args.consumers:
            subprocess.run(["node", Path(__file__).parent / "consumers/gltf_variants.mjs", derived], check=True)
    print("glTF variants ok")


if __name__ == "__main__":
    main()
