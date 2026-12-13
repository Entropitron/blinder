#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Archived and vendor glTF extensions, checked without the importer."""

import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from agent_e2e_test import McpClient
from gltf_core_test import glb, reject

SPECULAR = "KHR_materials_pbrSpecularGlossiness"
TECHNIQUES = "KHR_techniques_webgl"
XMP = "KHR_xmp"
JSON_LD = "KHR_xmp_json_ld"
PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC"
       "AAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=")
WHITE = [1, 1, 1]
SPECULAR_FACTORS = {
    "diffuseFactor": [0.2, 0.4, 0.6, 1], "specularFactor": [0.3, 0.5, 0.7],
    "glossinessFactor": 0.25, "diffuseTexture": {"index": 0, "texCoord": 0},
}


def _floats(*values):
    return struct.pack("<" + "f" * len(values), *values)


def fixture():
    blobs, views, accessors = [], [], []

    def add(values, kind, count, bounds=None, target=None):
        blob = _floats(*values)
        view = {"buffer": 0, "byteOffset": sum(map(len, blobs)), "byteLength": len(blob)}
        if target:
            view["target"] = target
        views.append(view)
        blobs.append(blob)
        accessor = {"bufferView": len(views) - 1, "componentType": 5126, "count": count, "type": kind}
        if bounds:
            accessor["min"], accessor["max"] = bounds
        accessors.append(accessor)
        return len(accessors) - 1

    position = add((0, 0, 0, 1, 0, 0, 0, 1, 0), "VEC3", 3, ([0, 0, 0], [1, 1, 0]), 34962)
    add((0, 0, 1, 0, 0, 1), "VEC2", 3, target=34962)
    scalar = add((0, 1, 2), "SCALAR", 3)
    other = add((1,), "SCALAR", 1)
    values = add((0, 0, 0), "VEC3", 1, ([0, 0, 0], [0, 0, 0]))
    time = add((0,), "SCALAR", 1, ([0], [0]))
    scale = add((1, 1, 1), "VEC3", 1, ([1, 1, 1], [1, 1, 1]))
    accessors.append(dict(accessors[position], name="spare"))
    data = b"".join(blobs)
    stage = {"name": "yaw", "type": "yRotate", "minimumValue": -90, "maximumValue": 90, "initialValue": 0}
    light = {"irradianceCoefficients": [WHITE] * 9, "specularImageSize": 1, "specularImages": [[0, 0, 0, 0, 0, 0]]}
    doc = {
        "asset": {"version": "2.0", "extensions": {XMP: {"packet": 0}}},
        "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [
            {"name": "Root", "children": [1]},
            {"name": "Card", "mesh": 0, "extras": {"keep": True}, "extensions": {XMP: {"packet": 0}}},
            {"name": "Lod"}, {"name": "LodFar"},
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": position, "TEXCOORD_0": 1}, "material": 0, "mode": 4}]}],
        "materials": [{"name": "Paint", "pbrMetallicRoughness": {"roughnessFactor": 1, "metallicFactor": 0},
                       "extensions": {TECHNIQUES: {"technique": 0, "values": {"scale": 1}}}}],
        "textures": [{"source": 0}, {"source": 1}], "images": [{"uri": PNG}, {"uri": PNG}],
        "animations": [{"name": "Hold", "channels": [{"sampler": 0, "target": {"node": 1, "path": "scale"}}],
                        "samplers": [{"input": time, "output": scale, "interpolation": "STEP"}]}],
        "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": len(data)}],
        "extensionsUsed": [TECHNIQUES, XMP], "extensionsRequired": [XMP],
        "extensions": {
            TECHNIQUES: {"programs": [{"name": "flat", "fragmentShader": 0, "vertexShader": 1}],
                         "shaders": [{"name": "frag", "type": 35632, "uri": "data:text/plain,void%20main(){}"},
                                     {"name": "vert", "type": 35633, "uri": "data:text/plain,void%20main(){}"}],
                         "techniques": [{"name": "flat", "program": 0}]},
            XMP: {"@context": {"dc": "http://purl.org/dc/elements/1.1/"},
                  "packets": [{"dc:title": "Legacy", "dc:creator": ["Kit"]}]},
        },
    }
    edits = [
        {"name": "ADOBE_materials_clearcoat_specular", "location": "material", "index": 0, "properties": {
            "clearcoatIor": 1.5, "clearcoatSpecularFactor": 0.4, "clearcoatSpecularTexture": {"index": 0}}},
        {"name": "ADOBE_materials_clearcoat_tint", "location": "material", "index": 0, "properties": {
            "clearcoatTintFactor": [0.2, 0.4, 0.6], "clearcoatTintTexture": {"index": 0}}},
        {"name": "ADOBE_materials_thin_transparency", "location": "material", "index": 0, "properties": {
            "transmissionFactor": 0.3, "ior": 1.33, "transmissionTexture": {"index": 0}}},
        {"name": "AGI_articulations", "location": "root", "properties": {
            "articulations": [{"name": "arm", "stages": [stage]}]}},
        {"name": "AGI_articulations", "location": "node", "index": 1, "properties": {
            "articulationName": "arm", "isAttachPoint": False}},
        {"name": "AGI_stk_metadata", "location": "root", "properties": {
            "solarPanelGroups": [{"name": "wing", "efficiency": 30}]}},
        {"name": "AGI_stk_metadata", "location": "node", "index": 1, "properties": {
            "solarPanelGroupName": "wing", "noObscuration": True}},
        {"name": "CESIUM_primitive_outline", "location": "primitive", "index": 0, "primitive": 0,
         "properties": {"indices": scalar}},
        {"name": "EXT_lights_ies", "location": "root", "properties": {"lights": [{
            "name": "spot", "uri": "data:application/x-ies-lm-63,IESNA:LM-63-2002",
            "mimeType": "application/x-ies-lm-63"}]}},
        {"name": "EXT_lights_ies", "location": "node", "index": 1, "properties": {
            "light": 0, "multiplier": 2, "color": [1, 0.9, 0.8]}},
        {"name": "EXT_lights_image_based", "location": "root", "properties": {"lights": [
            {**light, "intensity": 1}, {**light, "intensity": 0.5}]}},
        {"name": "EXT_lights_image_based", "location": "scene", "index": 0, "properties": {"light": 0}},
        {"name": "EXT_mesh_manifold", "location": "mesh", "index": 0, "required": True, "properties": {
            "manifoldPrimitive": {"attributes": {"POSITION": position}, "mode": 4},
            "mergeIndices": scalar, "mergeValues": values}},
        {"name": "EXT_mesh_primitive_edge_visibility", "location": "primitive", "index": 0, "primitive": 0,
         "properties": {"visibility": scalar, "material": 0, "lineStrings": [{"indices": scalar}]}},
        {"name": "EXT_mesh_primitive_restart", "location": "primitive", "index": 0, "primitive": 0,
         "properties": {"primitiveGroups": [{"primitives": [0], "indices": scalar}]}},
        {"name": "EXT_texture_astc", "location": "texture", "index": 0, "properties": {"source": 0}},
        {"name": "FB_geometry_metadata", "location": "scene", "index": 0, "properties": {
            "vertexCount": 3, "primitiveCount": 1, "sceneBounds": {"min": [0, 0, 0], "max": [1, 1, 0]}}},
        {"name": "GODOT_single_root", "location": "root"},
        {"name": "GRIFFEL_bim_data", "location": "root", "properties": {
            "propertyNames": ["zone"], "propertyValues": ["A"], "properties": [0], "types": ["text"]}},
        {"name": "GRIFFEL_bim_data", "location": "node", "index": 1, "properties": {
            "properties": [0], "type": 0, "bufferView": 0}},
        {"name": "MPEG_media", "location": "root", "properties": {"name": "library", "media": [{
            "name": "clip", "startTime": 0, "alternatives": [{"uri": "clip.mp4", "mimeType": "video/mp4"}]}]}},
        {"name": "MPEG_accessor_timed", "location": "accessor", "index": position, "properties": {
            "immutable": True, "bufferView": 0, "suggestedUpdateRate": 25}},
        {"name": "MPEG_animation_timing", "location": "animation", "index": 0, "properties": {"accessor": time}},
        {"name": "MPEG_audio_spatial", "location": "root", "properties": {
            "sources": [{"id": 1, "type": "Object", "accessors": [time], "pregain": 0, "playbackSpeed": 1}],
            "listener": {"id": 1}}},
        {"name": "MPEG_buffer_circular", "location": "buffer", "index": 0, "properties": {
            "count": 2, "media": 0, "tracks": [0]}},
        {"name": "MPEG_mesh_linking", "location": "mesh", "index": 0, "properties": {
            "correspondence": scalar, "mesh": scalar, "pose": scalar}},
        {"name": "MPEG_scene_dynamic", "location": "scene", "index": 0, "properties": {"media": 0, "track": 0}},
        {"name": "MPEG_texture_video", "location": "texture", "index": 0, "properties": {
            "accessor": position, "width": 1, "height": 1, "format": "RGB"}},
        {"name": "MPEG_viewport_recommended", "location": "root", "properties": {"viewports": [{
            "name": "wide", "type": "perspective", "translation": time}]}},
        {"name": "MSFT_lod", "location": "node", "index": 1, "properties": {"ids": [2]}},
        {"name": "MSFT_packing_normalRoughnessMetallic", "location": "material", "index": 0, "properties": {
            "normalRoughnessMetallicTexture": {"index": 0, "texCoord": 0}}},
        {"name": "MSFT_packing_occlusionRoughnessMetallic", "location": "material", "index": 0, "properties": {
            "occlusionRoughnessMetallicTexture": {"index": 0}, "normalTexture": {"index": 0}}},
        {"name": "MSFT_texture_dds", "location": "texture", "index": 0, "properties": {"source": 0}},
        {"name": "NV_materials_mdl", "location": "root", "properties": {
            "modules": [{"name": "main", "uri": "main.mdl", "mimeType": "application/mdl"}],
            "functionCalls": [{"functionName": "gltf_material", "module": 0, "type": {"typeName": "material"}}]}},
        {"name": "NV_materials_mdl", "location": "material", "index": 0, "properties": {"functionCall": 0}},
    ]
    return glb(doc, data), edits, {"scalar": scalar, "other": other, "time": time, "position": position}


def unpack(data):
    size, = struct.unpack_from("<I", data, 12)
    return json.loads(data[20:20 + size]), data[20 + size:]


def _request(client, source, output):
    report = client.tool("blinder_inspect_gltf", {"filepath": str(source)})[0]
    return {"filepath": str(source), "output": str(output), "expected_sha256": report["sha256"], "strict": True}


def _ext(doc, owner, name):
    return owner["extensions"][name]


def _row(report, name, location):
    found = [row for row in report["extension_report"] if row["name"] == name and row["location"] == location]
    assert len(found) == 1, (name, location, [(row["name"], row["location"]) for row in report["extension_report"]])
    return found[0]


def authored(client, root):
    source, output = root / "source.glb", root / "authored.glb"
    raw, edits, ids = fixture()
    source.write_bytes(raw)
    base = _request(client, source, output)
    for label, change in (
            ("unknown", {"extension_edits": [{"name": "NOT_AN_EXTENSION", "location": "root", "properties": {}}]}),
            ("empty", {"extension_edits": [{"name": "EXT_texture_astc", "location": "texture", "index": 0}]}),
            ("source", {"extension_edits": [{"name": "EXT_texture_astc", "location": "texture", "index": 0,
                                              "properties": {"source": 9}}]}),
            ("required", {"extension_edits": [{"name": "GODOT_single_root", "location": "root", "required": True}]}),
    ):
        reject(client, "derive_gltf", **base, **change)
        assert not output.exists(), label
    broken = json.loads(json.dumps(unpack(raw)[0]))
    broken["scenes"][0]["nodes"] = [0, 1]
    roots, opaque = root / "roots.glb", root / "opaque.glb"
    (root / "roots-src.glb").write_bytes(glb(broken, unpack(raw)[1][8:]))
    reject(client, "derive_gltf", **_request(client, root / "roots-src.glb", roots),
           extension_edits=[{"name": "GODOT_single_root", "location": "root"}])
    assert not roots.exists()
    broken = json.loads(json.dumps(unpack(raw)[0]))
    broken["extensionsUsed"].append("VENDOR_test")
    broken["extensions"]["VENDOR_test"] = {"note": "opaque"}
    (root / "opaque-src.glb").write_bytes(glb(broken, unpack(raw)[1][8:]))
    reject(client, "derive_gltf", **_request(client, root / "opaque-src.glb", opaque),
           nodes=[{"index": 1, "translation": [0, 1, 0]}])
    assert not opaque.exists()

    result = client.tool("blinder_derive_gltf", {
        **base, "extension_edits": edits,
        "materials": [{"index": 0, "extensions": {SPECULAR: SPECULAR_FACTORS}}],
    })[0]
    assert source.read_bytes() == raw and result["opaque_to_editor"] == []
    doc, binary = unpack(output.read_bytes())
    assert binary == unpack(raw)[1]
    material = doc["materials"][0]["extensions"]
    assert material[SPECULAR] == SPECULAR_FACTORS
    assert material["ADOBE_materials_clearcoat_specular"]["clearcoatIor"] == 1.5
    assert material["ADOBE_materials_thin_transparency"]["ior"] == 1.33
    assert material[TECHNIQUES] == {"technique": 0, "values": {"scale": 1}}
    assert doc["extensions"]["AGI_articulations"]["articulations"][0]["name"] == "arm"
    assert doc["nodes"][1]["extensions"]["AGI_articulations"]["isAttachPoint"] is False
    assert doc["extensions"]["EXT_lights_image_based"]["lights"][1]["intensity"] == 0.5
    manifold = doc["meshes"][0]["extensions"]["EXT_mesh_manifold"]
    assert manifold["manifoldPrimitive"]["attributes"]["POSITION"] == ids["position"]
    assert manifold["mergeIndices"] == ids["scalar"]
    assert "GODOT_single_root" in doc["extensionsUsed"] and "GODOT_single_root" not in doc["extensions"]
    assert doc["extensions"]["MPEG_media"]["name"] == "library"
    assert doc["extensions"]["NV_materials_mdl"]["functionCalls"][0]["functionName"] == "gltf_material"
    assert doc["extensionsRequired"] == [XMP, "EXT_mesh_manifold"]
    used = [TECHNIQUES, XMP, SPECULAR]
    for edit in edits:
        if edit["name"] not in used:
            used.append(edit["name"])
    assert doc["extensionsUsed"] == used
    listed = client.tool("blinder_inspect_gltf", {"filepath": str(output)})[0]
    assert listed["opaque_to_editor"] == []
    assert _row(listed, TECHNIQUES, "root")["fields"]["programs"] == 1
    assert _row(listed, TECHNIQUES, "material")["fields"]["values"] == ["scale"]
    assert _row(listed, XMP, "root")["fields"]["packets"] == 1
    assert _row(listed, XMP, "asset")["fields"]["packet"] == 0
    assert _row(listed, XMP, "node")["fields"]["packet"] == 0
    assert _row(listed, SPECULAR, "material")["fields"]["glossinessFactor"] == 0.25
    assert _row(listed, "GODOT_single_root", "extensionsUsed")["pointer"].startswith("/extensionsUsed/")
    for name, location in (
            ("ADOBE_materials_clearcoat_specular", "material"), ("ADOBE_materials_clearcoat_tint", "material"),
            ("ADOBE_materials_thin_transparency", "material"), ("AGI_articulations", "root"),
            ("AGI_articulations", "node"), ("AGI_stk_metadata", "root"), ("AGI_stk_metadata", "node"),
            ("CESIUM_primitive_outline", "primitive"), ("EXT_lights_ies", "root"), ("EXT_lights_ies", "node"),
            ("EXT_lights_image_based", "root"), ("EXT_lights_image_based", "scene"), ("EXT_mesh_manifold", "mesh"),
            ("EXT_mesh_primitive_edge_visibility", "primitive"), ("EXT_mesh_primitive_restart", "primitive"),
            ("EXT_texture_astc", "texture"), ("FB_geometry_metadata", "scene"), ("GRIFFEL_bim_data", "root"),
            ("GRIFFEL_bim_data", "node"), ("MPEG_accessor_timed", "accessor"), ("MPEG_animation_timing", "animation"),
            ("MPEG_audio_spatial", "root"), ("MPEG_buffer_circular", "buffer"), ("MPEG_media", "root"),
            ("MPEG_mesh_linking", "mesh"), ("MPEG_scene_dynamic", "scene"), ("MPEG_texture_video", "texture"),
            ("MPEG_viewport_recommended", "root"), ("MSFT_lod", "node"),
            ("MSFT_packing_normalRoughnessMetallic", "material"),
            ("MSFT_packing_occlusionRoughnessMetallic", "material"), ("MSFT_texture_dds", "texture"),
            ("NV_materials_mdl", "root"), ("NV_materials_mdl", "material")):
        assert _row(listed, name, location)["fields"], name
    assert _row(listed, "EXT_lights_ies", "node")["fields"]["multiplier"] == 2
    assert _row(listed, "MPEG_buffer_circular", "buffer")["fields"]["count"] == 2

    preserved = root / "preserved.glb"
    revised_edits = [
        {"name": "ADOBE_materials_clearcoat_specular", "location": "material", "index": 0,
         "properties": {"clearcoatSpecularFactor": 0.2}},
        {"name": "ADOBE_materials_clearcoat_tint", "location": "material", "index": 0,
         "properties": {"clearcoatTintFactor": [0, 0, 1]}},
        {"name": "ADOBE_materials_thin_transparency", "location": "material", "index": 0,
         "properties": {"transmissionFactor": 0.8}},
        {"name": "AGI_articulations", "location": "node", "index": 1, "properties": {"isAttachPoint": True}},
        {"name": "AGI_stk_metadata", "location": "node", "index": 1, "properties": {"noObscuration": False}},
        {"name": "CESIUM_primitive_outline", "location": "primitive", "index": 0, "primitive": 0,
         "properties": {"indices": ids["other"]}},
        {"name": "EXT_lights_ies", "location": "node", "index": 1, "properties": {"multiplier": 4}},
        {"name": "EXT_lights_image_based", "location": "scene", "index": 0, "properties": {"light": 1}},
        {"name": "EXT_mesh_manifold", "location": "mesh", "index": 0, "properties": {"mergeIndices": ids["other"]}},
        {"name": "EXT_mesh_primitive_edge_visibility", "location": "primitive", "index": 0, "primitive": 0,
         "properties": {"visibility": ids["other"]}},
        {"name": "EXT_mesh_primitive_restart", "location": "primitive", "index": 0, "primitive": 0,
         "properties": {"primitiveGroups": [{"primitives": [0], "indices": ids["other"]}]}},
        {"name": "EXT_texture_astc", "location": "texture", "index": 0, "properties": {"source": 1}},
        {"name": "FB_geometry_metadata", "location": "scene", "index": 0, "properties": {"vertexCount": 4}},
        {"name": "GRIFFEL_bim_data", "location": "root", "properties": {"propertyValues": ["A2"]}},
        {"name": "MPEG_accessor_timed", "location": "accessor", "index": ids["position"],
         "properties": {"suggestedUpdateRate": 30}},
        {"name": "MPEG_animation_timing", "location": "animation", "index": 0, "properties": {"accessor": ids["scalar"]}},
        {"name": "MPEG_audio_spatial", "location": "root", "properties": {"sources": [{
            "id": 1, "type": "Object", "accessors": [ids["time"]], "pregain": 1, "playbackSpeed": 1}]}},
        {"name": "MPEG_buffer_circular", "location": "buffer", "index": 0, "properties": {"count": 3}},
        {"name": "MPEG_media", "location": "root", "properties": {"media": [{
            "name": "clip", "startTime": 1, "alternatives": [{"uri": "clip.mp4", "mimeType": "video/mp4"}]}]}},
        {"name": "MPEG_mesh_linking", "location": "mesh", "index": 0, "properties": {"correspondence": ids["other"]}},
        {"name": "MPEG_scene_dynamic", "location": "scene", "index": 0, "properties": {"track": 1}},
        {"name": "MPEG_texture_video", "location": "texture", "index": 0, "properties": {"width": 2}},
        {"name": "MPEG_viewport_recommended", "location": "root", "properties": {"viewports": [{
            "name": "tight", "type": "perspective", "translation": ids["time"]}]}},
        {"name": "MSFT_lod", "location": "node", "index": 1, "properties": {"ids": [3]}},
        {"name": "MSFT_packing_normalRoughnessMetallic", "location": "material", "index": 0, "properties": {
            "normalRoughnessMetallicTexture": {"index": 1, "texCoord": 0}}},
        {"name": "MSFT_packing_occlusionRoughnessMetallic", "location": "material", "index": 0, "properties": {
            "occlusionRoughnessMetallicTexture": {"index": 1}}},
        {"name": "MSFT_texture_dds", "location": "texture", "index": 0, "properties": {"source": 1}},
        {"name": "NV_materials_mdl", "location": "root", "properties": {"functionCalls": [{
            "functionName": "edited", "module": 0, "type": {"typeName": "material"}}]}},
    ]
    before = output.read_bytes()
    patched = client.tool("blinder_derive_gltf", {
        **_request(client, output, preserved), "extension_edits": revised_edits,
        "nodes": [{"index": 1, "translation": [0, 1, 0]}],
        "materials": [{"index": 0, "roughnessFactor": 0.6, "extensions": {SPECULAR: {"glossinessFactor": 0.5}}}],
    })[0]
    assert output.read_bytes() == before and patched["opaque_to_editor"] == []
    revised, revised_bin = unpack(preserved.read_bytes())
    assert revised_bin == binary
    assert revised["nodes"][0].get("translation") is None and revised["nodes"][1]["translation"] == [0, 1, 0]
    assert revised["nodes"][1]["extras"] == {"keep": True}
    assert revised["materials"][0]["pbrMetallicRoughness"]["roughnessFactor"] == 0.6
    layer = revised["materials"][0]["extensions"]
    assert layer[SPECULAR]["glossinessFactor"] == 0.5 and layer[SPECULAR]["diffuseFactor"] == [0.2, 0.4, 0.6, 1]
    assert layer[SPECULAR]["diffuseTexture"] == {"index": 0, "texCoord": 0}
    assert layer["ADOBE_materials_clearcoat_specular"]["clearcoatSpecularFactor"] == 0.2
    assert layer["ADOBE_materials_clearcoat_specular"]["clearcoatSpecularTexture"] == {"index": 0}
    assert layer["ADOBE_materials_clearcoat_tint"]["clearcoatTintTexture"] == {"index": 0}
    assert layer["ADOBE_materials_thin_transparency"]["transmissionFactor"] == 0.8
    assert layer["ADOBE_materials_thin_transparency"]["ior"] == 1.33
    assert layer[TECHNIQUES] == {"technique": 0, "values": {"scale": 1}}
    assert revised["extensions"][TECHNIQUES]["programs"][0]["name"] == "flat"
    assert revised["extensions"][XMP]["packets"] == [{"dc:title": "Legacy", "dc:creator": ["Kit"]}]
    assert revised["asset"]["extensions"][XMP] == {"packet": 0}
    assert revised["nodes"][1]["extensions"][XMP] == {"packet": 0}
    assert revised["nodes"][1]["extensions"]["AGI_articulations"]["articulationName"] == "arm"
    assert revised["nodes"][1]["extensions"]["AGI_articulations"]["isAttachPoint"] is True
    assert revised["nodes"][1]["extensions"]["EXT_lights_ies"]["color"] == [1, 0.9, 0.8]
    assert revised["nodes"][1]["extensions"]["EXT_lights_ies"]["multiplier"] == 4
    assert revised["scenes"][0]["extensions"]["EXT_lights_image_based"]["light"] == 1
    assert revised["extensions"]["EXT_lights_image_based"]["lights"][0]["intensity"] == 1
    mesh = revised["meshes"][0]["extensions"]
    assert mesh["EXT_mesh_manifold"]["mergeIndices"] == ids["other"]
    assert mesh["EXT_mesh_manifold"]["manifoldPrimitive"]["attributes"]["POSITION"] == ids["position"]
    assert mesh["MPEG_mesh_linking"]["mesh"] == ids["scalar"] and mesh["MPEG_mesh_linking"]["correspondence"] == ids["other"]
    primitive = revised["meshes"][0]["primitives"][0]["extensions"]
    assert primitive["EXT_mesh_primitive_edge_visibility"]["lineStrings"] == [{"indices": ids["scalar"]}]
    assert primitive["EXT_mesh_primitive_edge_visibility"]["visibility"] == ids["other"]
    assert primitive["CESIUM_primitive_outline"]["indices"] == ids["other"]
    assert revised["textures"][0]["extensions"]["EXT_texture_astc"]["source"] == 1
    assert revised["textures"][0]["extensions"]["MSFT_texture_dds"]["source"] == 1
    assert revised["textures"][0]["extensions"]["MPEG_texture_video"]["height"] == 1
    assert revised["textures"][0]["extensions"]["MPEG_texture_video"]["width"] == 2
    assert revised["scenes"][0]["extensions"]["FB_geometry_metadata"]["primitiveCount"] == 1
    assert revised["scenes"][0]["extensions"]["FB_geometry_metadata"]["vertexCount"] == 4
    assert revised["extensions"]["GRIFFEL_bim_data"]["propertyNames"] == ["zone"]
    assert revised["extensions"]["GRIFFEL_bim_data"]["propertyValues"] == ["A2"]
    assert revised["accessors"][ids["position"]]["extensions"]["MPEG_accessor_timed"]["immutable"] is True
    assert revised["accessors"][ids["position"]]["extensions"]["MPEG_accessor_timed"]["suggestedUpdateRate"] == 30
    assert revised["animations"][0]["extensions"]["MPEG_animation_timing"]["accessor"] == ids["scalar"]
    assert revised["extensions"]["MPEG_audio_spatial"]["listener"] == {"id": 1}
    assert revised["extensions"]["MPEG_audio_spatial"]["sources"][0]["pregain"] == 1
    assert revised["buffers"][0]["extensions"]["MPEG_buffer_circular"]["count"] == 3
    assert revised["buffers"][0]["extensions"]["MPEG_buffer_circular"]["media"] == 0
    assert revised["extensions"]["MPEG_media"]["name"] == "library"
    assert revised["extensions"]["MPEG_media"]["media"][0]["startTime"] == 1
    assert revised["scenes"][0]["extensions"]["MPEG_scene_dynamic"]["media"] == 0
    assert revised["scenes"][0]["extensions"]["MPEG_scene_dynamic"]["track"] == 1
    assert revised["extensions"]["MPEG_viewport_recommended"]["viewports"][0]["translation"] == ids["time"]
    assert revised["nodes"][1]["extensions"]["MSFT_lod"]["ids"] == [3]
    assert layer["MSFT_packing_occlusionRoughnessMetallic"]["normalTexture"] == {"index": 0}
    assert revised["extensions"]["NV_materials_mdl"]["modules"][0]["name"] == "main"
    assert revised["extensions"]["NV_materials_mdl"]["functionCalls"][0]["functionName"] == "edited"
    assert "GODOT_single_root" in revised["extensionsUsed"] and "GODOT_single_root" not in revised.get("extensions", {})
    assert revised["extensionsRequired"] == [XMP, "EXT_mesh_manifold"]
    assert revised["extensionsUsed"] == used
    assert revised["accessors"][-1]["name"] == "spare" and len(revised["bufferViews"]) == len(doc["bufferViews"])
    assert revised["nodes"][1]["extensions"]["GRIFFEL_bim_data"]["bufferView"] == 0

    migrated = root / "migrated.glb"
    moved = client.tool("blinder_derive_gltf", {**_request(client, preserved, migrated), "migrate_xmp": True})[0]
    assert moved["opaque_to_editor"] == []
    final, final_bin = unpack(migrated.read_bytes())
    assert final_bin == binary and XMP not in final["extensions"] and XMP not in final["extensionsUsed"]
    assert XMP not in final["extensionsRequired"] and JSON_LD in final["extensionsRequired"]
    assert "EXT_mesh_manifold" in final["extensionsRequired"] and JSON_LD in final["extensionsUsed"]
    packet = final["extensions"][JSON_LD]["packets"][0]
    assert packet["@context"]["dc"] == "http://purl.org/dc/elements/1.1/" and packet["dc:title"] == "Legacy"
    assert final["asset"]["extensions"][JSON_LD] == {"packet": 0}
    assert final["nodes"][1]["extensions"][JSON_LD] == {"packet": 0}
    assert XMP not in final["asset"]["extensions"] and XMP not in final["nodes"][1]["extensions"]
    assert final["extensions"][TECHNIQUES]["shaders"][0]["name"] == "frag"
    assert final["materials"][0]["extensions"][SPECULAR]["glossinessFactor"] == 0.5
    readable = root / "readable.glb"
    plain = json.loads(json.dumps(unpack(raw)[0]))
    for owner in (plain, plain["asset"], plain["materials"][0], plain["nodes"][1]):
        owner.pop("extensions", None)
    plain.pop("extensionsUsed", None)
    plain.pop("extensionsRequired", None)
    plain_src = root / "plain-src.glb"
    plain_src.write_bytes(glb(plain, binary[8:]))
    client.tool("blinder_derive_gltf", {
        **_request(client, plain_src, readable),
        "materials": [{"index": 0, "extensions": {SPECULAR: {**SPECULAR_FACTORS, "glossinessFactor": 0.5}}}],
    })
    return preserved, readable


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        client = McpClient(options.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            preserved, readable = authored(client, Path(temp))
        finally:
            client.close()
        if options.consumers:
            script = Path(__file__).parent / "consumers/gltf_vendor_archived.mjs"
            subprocess.run(["node", script, preserved, readable], check=True)
