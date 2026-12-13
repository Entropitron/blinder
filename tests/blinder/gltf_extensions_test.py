#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Node interactivity, diffuse transmission and XMP edits, checked without the importer."""

import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from agent_e2e_test import McpClient
from gltf_core_test import glb, reject

TRANSMISSION = "KHR_materials_diffuse_transmission"
VISIBILITY = "KHR_node_visibility"
SELECTABILITY = "KHR_node_selectability"
HOVERABILITY = "KHR_node_hoverability"
XMP = "KHR_xmp_json_ld"
FACTOR = {"diffuseTransmissionFactor": 0.5, "diffuseTransmissionColorFactor": [0.25, 0.5, 0.75]}
PACKET = {"@context": {"dc": "http://purl.org/dc/elements/1.1/"}, "dc:title": "Sample", "dc:creator": ["Blinder"]}
NODE_FLAGS = (
    {VISIBILITY: {"visible": False}, SELECTABILITY: {"selectable": False}, HOVERABILITY: {"hoverable": True}},
    {VISIBILITY: {"visible": True}, SELECTABILITY: {"selectable": True}, HOVERABILITY: {"hoverable": False}},
)


def fixture():
    data = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    doc = {
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0, 1]}],
        "nodes": [{"name": "Hidden", "mesh": 0}, {"name": "Shown", "mesh": 1, "extras": {"keep": True}}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "material": 0}]} for _ in range(2)],
        "materials": [{"name": "Glass", "pbrMetallicRoughness": {"roughnessFactor": 1, "metallicFactor": 0}}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
                       "min": [0, 0, 0], "max": [1, 1, 0]}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(data), "target": 34962}],
        "buffers": [{"byteLength": len(data)}],
    }
    return glb(doc, data)


def unpack(data):
    size, = struct.unpack_from("<I", data, 12)
    return json.loads(data[20:20 + size]), data[20 + size:]


def authored(client, root):
    source, output = root / "source.glb", root / "extended.glb"
    raw = fixture()
    source.write_bytes(raw)
    info = client.tool("blinder_inspect_gltf", {"filepath": str(source)})[0]

    def request(src, dst):
        report = info if src == source else client.tool("blinder_inspect_gltf", {"filepath": str(src)})[0]
        return {"filepath": str(src), "output": str(dst), "expected_sha256": report["sha256"], "strict": True}

    base = request(source, output)
    nodes = [{"index": index, "extensions": flags} for index, flags in enumerate(NODE_FLAGS)]
    xmp = {"context": PACKET["@context"], "properties": {"dc:title": "Sample", "dc:creator": ["Blinder"]}}
    material = {"index": 0, "extensions": {TRANSMISSION: FACTOR}}
    for label, change in (
            ("empty flags", {"nodes": [{"index": 0, "extensions": {}}]}),
            ("bool as int", {"nodes": [{"index": 0, "extensions": {VISIBILITY: {"visible": 1}}}]}),
            ("unknown flag", {"nodes": [{"index": 0, "extensions": {VISIBILITY: {"visible": False, "extra": True}}}]}),
            ("unknown extension", {"nodes": [{"index": 0, "extensions": {"KHR_node_unknown": {"visible": True}}}]}),
            ("empty context", {"xmp": {"context": {}, "properties": {"dc:title": "Sample"}}}),
            ("empty prefix", {"xmp": {"context": {"": "http://example.test/"}, "properties": {"dc:title": "Sample"}}}),
            ("empty uri", {"xmp": {"context": {"dc": ""}, "properties": {"dc:title": "Sample"}}}),
            ("empty properties", {"xmp": {"context": PACKET["@context"], "properties": {}}}),
            ("context collision", {"xmp": {"context": PACKET["@context"], "properties": {"@context": {}}}}),
            ("node index", {"xmp": {**xmp, "target": "node"}}),
            ("asset index", {"xmp": {**xmp, "target_index": 0}}),
            ("factor range", {"materials": [{"index": 0, "extensions": {TRANSMISSION: {"diffuseTransmissionFactor": 2}}}]}),
            ("duplicate visible", {"nodes": [nodes[0], nodes[0]]}),
    ):
        reject(client, "derive_gltf", **base, **change)
        assert not output.exists(), label
    result = client.tool("blinder_derive_gltf", {**base, "nodes": nodes, "materials": [material], "xmp": xmp})[0]
    assert source.read_bytes() == raw and result["opaque_to_editor"] == []
    doc, binary = unpack(output.read_bytes())
    assert binary == unpack(raw)[1]
    assert set(result["edited_properties"]) == {
        f"/nodes/0/extensions/{VISIBILITY}/visible",
        f"/nodes/0/extensions/{SELECTABILITY}/selectable",
        f"/nodes/0/extensions/{HOVERABILITY}/hoverable",
        f"/nodes/1/extensions/{VISIBILITY}/visible",
        f"/nodes/1/extensions/{SELECTABILITY}/selectable",
        f"/nodes/1/extensions/{HOVERABILITY}/hoverable",
        f"/materials/0/extensions/{TRANSMISSION}/diffuseTransmissionFactor",
        f"/materials/0/extensions/{TRANSMISSION}/diffuseTransmissionColorFactor",
        f"/extensions/{XMP}/packets/0",
        f"/asset/extensions/{XMP}/packet",
    }
    assert doc["extensionsUsed"] == [VISIBILITY, SELECTABILITY, HOVERABILITY, TRANSMISSION, XMP]
    assert "extensionsRequired" not in doc
    assert doc["extensions"][XMP]["packets"] == [PACKET]
    assert doc["asset"]["extensions"][XMP] == {"packet": 0}
    assert doc["materials"][0]["extensions"][TRANSMISSION] == FACTOR
    assert doc["nodes"][0]["extensions"] == NODE_FLAGS[0] and "extras" not in doc["nodes"][0]
    assert doc["nodes"][1]["extensions"] == NODE_FLAGS[1] and doc["nodes"][1]["extras"] == {"keep": True}
    listed = client.tool("blinder_inspect_gltf", {"filepath": str(output), "section": "nodes"})[0]
    assert listed["opaque_to_editor"] == [] and listed["extensions_required"] == []
    assert listed["extensions_used"] == doc["extensionsUsed"]
    assert listed["page"]["entries"][1]["extras"] == {"keep": True}
    assert listed["page"]["entries"][0]["extensions"][VISIBILITY] == {"visible": False}

    doc["nodes"][0]["extras"] = {"lot": 17}
    doc["nodes"][0]["extensions"][VISIBILITY]["extras"] = {"note": "keep"}
    doc["extensions"][XMP]["packets"].append({"@context": {"ex": "http://example.test/ns#"}, "ex:id": "prior"})
    doc["extensionsRequired"] = [XMP]
    again_src, again = root / "again.glb", root / "again-out.glb"
    again_src.write_bytes(glb(doc, binary[8:]))
    before = again_src.read_bytes()
    second_xmp = {"context": {"ex": "http://example.test/ns#"}, "properties": {"ex:id": "second"},
                  "target": "node", "target_index": 1}
    patched = client.tool("blinder_derive_gltf", {
        **request(again_src, again),
        "nodes": [{"index": 1, "extensions": {HOVERABILITY: {"hoverable": True}}}],
        "xmp": second_xmp,
    })[0]
    assert again_src.read_bytes() == before and patched["opaque_to_editor"] == []
    revised, revised_bin = unpack(again.read_bytes())
    assert revised_bin == binary
    assert revised["nodes"][0]["extras"] == {"lot": 17}
    assert revised["nodes"][0]["extensions"][VISIBILITY] == {"visible": False, "extras": {"note": "keep"}}
    assert revised["nodes"][0]["extensions"][SELECTABILITY] == NODE_FLAGS[0][SELECTABILITY]
    assert revised["nodes"][1]["extensions"][HOVERABILITY] == {"hoverable": True}
    assert revised["nodes"][1]["extras"] == {"keep": True}
    assert revised["extensions"][XMP]["packets"][:2] == doc["extensions"][XMP]["packets"][:2]
    assert revised["extensions"][XMP]["packets"][2] == {"@context": second_xmp["context"], "ex:id": "second"}
    assert revised["asset"]["extensions"][XMP] == {"packet": 0}
    assert revised["nodes"][1]["extensions"][XMP] == {"packet": 2}
    assert revised["extensionsRequired"] == [XMP]
    assert XMP in revised["extensionsUsed"] and revised["extensionsUsed"].count(XMP) == 1

    conflict = root / "conflict.glb"
    pointer = f"/nodes/0/extensions/{VISIBILITY}/visible"
    doc["extensionsUsed"].append("KHR_animation_pointer")
    doc["animations"] = [{"channels": [{"sampler": 0, "target": {"path": "pointer", "extensions": {
        "KHR_animation_pointer": {"pointer": pointer}}}}], "samplers": [{"input": 0, "output": 1}]}]
    conflict_src = root / "conflict-src.glb"
    conflict_src.write_bytes(glb(doc, binary[8:]))
    reject(client, "derive_gltf", **request(conflict_src, conflict),
           nodes=[{"index": 0, "extensions": {VISIBILITY: {"visible": True}}}])
    assert not conflict.exists()
    webp = _webp_export(client, root)
    return output, webp


def _webp_export(client, root):
    import zlib

    def chunk(tag, payload):
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

    rows = b"".join(b"\x00" + bytes((40, 140, 220, 255)) * 16 for _ in range(16))
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 16, 16, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )
    tex = root / "albedo.png"
    tex.write_bytes(png)
    client.tool("blinder_compile_scene", {
        "clear": True,
        "spec": {
            "schema_version": "1.0",
            "materials": {
                "WebPMat": {
                    "pbr": {
                        "base_color_image": str(tex),
                        "metallic": 0.0,
                        "roughness": 0.6,
                    }
                }
            },
            "objects": [{"name": "Tile", "kind": "cube", "params": {"size": 1.0}, "material": "WebPMat"}],
        },
    })
    out = root / "tile_webp.glb"
    client.tool("blinder_export_asset", {"filepath": str(out), "profile": "gltf_webp", "qa_enabled": False})
    doc, _binary = unpack(out.read_bytes())
    assert "EXT_texture_webp" in doc.get("extensionsUsed", [])
    assert any(img.get("mimeType") == "image/webp" for img in doc.get("images", []))
    assert any("EXT_texture_webp" in tex_obj.get("extensions", {}) for tex_obj in doc.get("textures", []))
    analyzed = client.tool("blinder_analyze_realtime", {"filepath": str(out)})[0]
    assert analyzed["textures"]["encoded_bytes"] > 0
    assert analyzed["textures"]["images"][0]["width"] == 16 and analyzed["textures"]["images"][0]["height"] == 16
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        client = McpClient(options.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            path, webp = authored(client, Path(temp))
        finally:
            client.close()
        if options.consumers:
            script = Path(__file__).parent / "consumers/gltf_extensions.mjs"
            subprocess.run(["node", script, path, webp], check=True)
