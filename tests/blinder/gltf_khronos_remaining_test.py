#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Retroreflection, Gaussian splats, and behavior graphs, checked without the importer."""

import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from agent_e2e_test import McpClient
from gltf_core_test import glb, reject

RETRO = "KHR_materials_retroreflection"
SPLATS = "KHR_gaussian_splatting"
GRAPH = "KHR_interactivity"
PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC"
       "AAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=")
FACTOR = {"retroreflectionFactor": 0.8, "retroreflectionRoughnessFactor": 0.2,
          "retroreflectionTexture": {"index": 0, "texCoord": 0}}
BEHAVIOR = {
    "types": [{"signature": "float"}],
    "declarations": [{"op": "event/onStart"}],
    "nodes": [{"declaration": 0}],
    "variables": [{"type": 0, "value": [1]}],
    "events": [{"id": "tick"}],
}


def _floats(*values):
    return struct.pack("<" + "f" * len(values), *values)


def fixture():
    blobs, views, accessors = [], [], []

    def add(values, kind, count, bounds=None):
        blob = _floats(*values)
        views.append({"buffer": 0, "byteOffset": sum(map(len, blobs)), "byteLength": len(blob)})
        blobs.append(blob)
        accessor = {"bufferView": len(views) - 1, "componentType": 5126, "count": count, "type": kind}
        if bounds:
            accessor["min"], accessor["max"] = bounds
        accessors.append(accessor)
        return len(accessors) - 1

    position = add((0, 0, 0, 1, 0, 0, 0, 1, 0), "VEC3", 3, ([0, 0, 0], [1, 1, 0]))
    uv = add((0, 0, 1, 0, 0, 1), "VEC2", 3)
    point = add((0, 0, 0), "VEC3", 1, ([0, 0, 0], [0, 0, 0]))
    rotation = add((0, 0, 0, 1), "VEC4", 1)
    scale = add((0.1, 0.2, 0.3), "VEC3", 1)
    opacity = add((0.5,), "SCALAR", 1)
    shading = add((0.2, 0, 0), "VEC3", 1)
    data = b"".join(blobs)
    attributes = {
        f"{SPLATS}:ROTATION": rotation, f"{SPLATS}:SCALE": scale, f"{SPLATS}:OPACITY": opacity,
        f"{SPLATS}:SH_DEGREE_0_COEF_0": shading,
        "_ROTATION": rotation, "_SCALE": scale, "_OPACITY": opacity, "SH_DEGREE_0_COEF_0": shading,
    }
    doc = {
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "Card", "mesh": 0}],
        "meshes": [{"name": "Board", "primitives": [
            {"attributes": {"POSITION": position, "TEXCOORD_0": uv}, "material": 0, "mode": 4},
            {"attributes": {"POSITION": point}, "mode": 0},
        ]}],
        "materials": [{"name": "Tape", "pbrMetallicRoughness": {"roughnessFactor": 1, "metallicFactor": 0}}],
        "textures": [{"source": 0}], "images": [{"uri": PNG}],
        "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": len(data)}],
    }
    return glb(doc, data), attributes


def unpack(data):
    size, = struct.unpack_from("<I", data, 12)
    return json.loads(data[20:20 + size]), data[20 + size:]


def _request(client, source, output):
    report = client.tool("blinder_inspect_gltf", {"filepath": str(source)})[0]
    return {"filepath": str(source), "output": str(output), "expected_sha256": report["sha256"], "strict": True}


def _row(report, name, location):
    found = [row for row in report["extension_report"] if row["name"] == name and row["location"] == location]
    assert len(found) == 1, (name, location, report["extension_report"])
    return found[0]


def authored(client, root):
    source, output = root / "source.glb", root / "authored.glb"
    raw, attributes = fixture()
    source.write_bytes(raw)
    base = _request(client, source, output)
    splats = {"mesh": 0, "primitive": 1, "kernel": "ellipse", "colorSpace": "lin_rec709_display",
              "sortingMethod": "cameraDistance", "projection": "perspective", "attributes": attributes}
    behavior = {"graphs": [BEHAVIOR], "graph": 0}
    material = {"index": 0, "extensions": {RETRO: FACTOR}}
    for label, change in (
            ("factor", {"materials": [{"index": 0, "extensions": {RETRO: {"retroreflectionFactor": 2}}}]}),
            ("roughness", {"materials": [{"index": 0, "extensions": {RETRO: {"retroreflectionRoughnessFactor": -0.1}}}]}),
            ("texture", {"materials": [{"index": 0, "extensions": {RETRO: {"retroreflectionTexture": {"index": 4}}}}]}),
            ("triangles", {"splats": {**splats, "primitive": 0}}),
            ("attribute", {"splats": {**splats, "attributes": {"COLOR_0": attributes[f"{SPLATS}:SCALE"]}}}),
            ("coef", {"splats": {**splats, "attributes": {f"{SPLATS}:SH_DEGREE_1_COEF_9": attributes[f"{SPLATS}:SCALE"]}}}),
            ("partial", {"splats": {**splats, "attributes": {f"{SPLATS}:ROTATION": attributes[f"{SPLATS}:ROTATION"]}}}),
            ("declaration", {"interactivity": {"graphs": [{"declarations": [{}], "nodes": [{"declaration": 0}]}]}}),
            ("range", {"interactivity": {"graphs": [{**BEHAVIOR, "nodes": [{"declaration": 3}]}]}}),
            ("empty", {"interactivity": {}}),
    ):
        reject(client, "derive_gltf", **base, **change)
        assert not output.exists(), label
    result = client.tool("blinder_derive_gltf", {
        **base, "materials": [material], "splats": splats, "interactivity": behavior,
    })[0]
    assert source.read_bytes() == raw and result["opaque_to_editor"] == []
    doc, binary = unpack(output.read_bytes())
    assert binary == unpack(raw)[1]
    assert doc["materials"][0]["extensions"][RETRO] == FACTOR
    assert doc["meshes"][0]["primitives"][1]["extensions"][SPLATS]["kernel"] == "ellipse"
    assert doc["meshes"][0]["primitives"][1]["attributes"][f"{SPLATS}:OPACITY"] == attributes[f"{SPLATS}:OPACITY"]
    assert doc["meshes"][0]["primitives"][1]["attributes"]["_SCALE"] == attributes["_SCALE"]
    assert doc["extensions"][GRAPH]["graphs"] == [BEHAVIOR]
    assert doc["extensions"][GRAPH]["graph"] == 0
    assert doc["extensionsUsed"] == [RETRO, SPLATS, GRAPH] and "extensionsRequired" not in doc
    listed = client.tool("blinder_inspect_gltf", {"filepath": str(output)})[0]
    assert listed["opaque_to_editor"] == []
    retro = _row(listed, RETRO, "material")
    assert retro["fields"]["retroreflectionFactor"] == 0.8
    assert retro["fields"]["retroreflectionTexture"]["index"] == 0
    splat = _row(listed, SPLATS, "primitive")
    assert splat["fields"]["colorSpace"] == "lin_rec709_display"
    assert f"{SPLATS}:ROTATION" in splat["fields"]["attributes"] and "_OPACITY" in splat["fields"]["attributes"]
    interactive = _row(listed, GRAPH, "root")
    assert interactive["fields"]["graph"] == 0 and interactive["fields"]["parts"] == [
        {"declarations": 1, "nodes": 1, "variables": 1, "events": 1, "types": 1}]

    doc["extensionsRequired"] = [SPLATS]
    doc["meshes"][0]["primitives"][1]["extensions"][SPLATS]["extras"] = {"note": "keep"}
    doc["accessors"].append(dict(doc["accessors"][0], name="spare"))
    again_src, again = root / "again.glb", root / "preserved.glb"
    again_src.write_bytes(glb(doc, binary[8:]))
    before = again_src.read_bytes()
    patched = client.tool("blinder_derive_gltf", {
        **_request(client, again_src, again),
        "nodes": [{"index": 0, "translation": [0, 1, 0]}],
        "materials": [{"index": 0, "extensions": {RETRO: {"retroreflectionRoughnessFactor": 0.4}}}],
        "splats": {"mesh": 0, "primitive": 1, "sortingMethod": "backToFront"},
        "interactivity": {"replace": [{"index": 0, "events": [{"id": "tock"}]}]},
    })[0]
    assert again_src.read_bytes() == before and patched["opaque_to_editor"] == []
    revised, revised_bin = unpack(again.read_bytes())
    assert revised_bin == binary
    assert revised["nodes"][0]["translation"] == [0, 1, 0]
    layer = revised["materials"][0]["extensions"][RETRO]
    assert layer["retroreflectionFactor"] == 0.8 and layer["retroreflectionRoughnessFactor"] == 0.4
    assert layer["retroreflectionTexture"] == FACTOR["retroreflectionTexture"]
    primitive = revised["meshes"][0]["primitives"][1]
    assert primitive["extensions"][SPLATS]["kernel"] == "ellipse"
    assert primitive["extensions"][SPLATS]["sortingMethod"] == "backToFront"
    assert primitive["extensions"][SPLATS]["extras"] == {"note": "keep"}
    assert primitive["attributes"][f"{SPLATS}:SH_DEGREE_0_COEF_0"] == attributes[f"{SPLATS}:SH_DEGREE_0_COEF_0"]
    assert primitive["attributes"]["SH_DEGREE_0_COEF_0"] == attributes["SH_DEGREE_0_COEF_0"]
    assert revised["extensions"][GRAPH]["graphs"][0]["events"] == [{"id": "tock"}]
    assert revised["extensions"][GRAPH]["graphs"][0]["nodes"] == BEHAVIOR["nodes"]
    assert revised["extensions"][GRAPH]["graph"] == 0
    assert revised["extensionsRequired"] == [SPLATS]
    assert revised["extensionsUsed"] == [RETRO, SPLATS, GRAPH]
    assert len(revised["accessors"]) == len(doc["accessors"]) and revised["accessors"][-1]["name"] == "spare"
    assert len(revised["bufferViews"]) == len(doc["bufferViews"])

    conflict = root / "conflict.glb"
    pointer = f"/materials/0/extensions/{RETRO}/retroreflectionFactor"
    doc["extensionsUsed"].append("KHR_animation_pointer")
    doc["animations"] = [{"channels": [{"sampler": 0, "target": {"path": "pointer", "extensions": {
        "KHR_animation_pointer": {"pointer": pointer}}}}], "samplers": [{"input": 0, "output": 1}]}]
    conflict_src = root / "conflict-src.glb"
    conflict_src.write_bytes(glb(doc, binary[8:]))
    reject(client, "derive_gltf", **_request(client, conflict_src, conflict),
           materials=[{"index": 0, "extensions": {RETRO: {"retroreflectionFactor": 0.1}}}])
    assert not conflict.exists()
    interactive = root / "interactive.glb"
    client.tool("blinder_derive_gltf", {
        **_request(client, source, interactive),
        "materials": [material], "interactivity": behavior,
    })
    return again, interactive


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        client = McpClient(options.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            preserved, interactive = authored(client, Path(temp))
        finally:
            client.close()
        if options.consumers:
            script = Path(__file__).parent / "consumers/gltf_khronos_remaining.mjs"
            subprocess.run(["node", script, preserved, interactive], check=True)
