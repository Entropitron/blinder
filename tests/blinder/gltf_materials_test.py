#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Native physical-material edits, independent of the scene importer and exporter."""

import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from agent_e2e_test import McpClient
from gltf_animation_test import fixture
from gltf_core_test import glb, reject

LAYERS = {
    "KHR_materials_sheen": {"sheenColorFactor": [.2, .4, .7], "sheenRoughnessFactor": .7},
    "KHR_materials_specular": {"specularColorFactor": [.4, .5, .6], "specularFactor": .9},
    "KHR_materials_clearcoat": {"clearcoatFactor": .7, "clearcoatRoughnessFactor": .1},
    "KHR_materials_ior": {"ior": 1.46},
    "KHR_materials_transmission": {"transmissionFactor": .6},
    "KHR_materials_volume": {"thicknessFactor": .12, "attenuationDistance": 2.3,
                             "attenuationColor": [.1, .4, .6]},
    "KHR_materials_dispersion": {"dispersion": .025},
    "KHR_materials_iridescence": {"iridescenceFactor": .3, "iridescenceIor": 1.32,
                                  "iridescenceThicknessMinimum": 135, "iridescenceThicknessMaximum": 407},
    "KHR_materials_anisotropy": {"anisotropyStrength": .45, "anisotropyRotation": -1.2},
    "KHR_materials_diffuse_roughness": {"diffuseRoughnessFactor": .36},
    "KHR_materials_emissive_strength": {"emissiveStrength": 3.2},
}


def unpack(data):
    size, = struct.unpack_from("<I", data, 12)
    return json.loads(data[20:20+size]), data[20+size:]


def test(client, root):
    source, output = root / "source.glb", root / "finish.glb"
    source.write_bytes(fixture())

    def inspect(path):
        return client.tool("blinder_inspect_gltf", {"filepath": str(path), "section": "materials"})[0]

    def args(src, dst):
        return {"filepath": str(src), "output": str(dst), "expected_sha256": inspect(src)["sha256"], "strict": True}

    request = args(source, output)
    for bad in ({"KHR_materials_clearcoat": {"clearcoatFactor": 2}},
                {"KHR_materials_ior": {"ior": .25}}, {"KHR_materials_specular": {"specularFactor": True}},
                {"KHR_materials_iridescence": {"iridescenceThicknessMaximum": 50}},
                {"KHR_materials_volume": {"thicknessFactor": .2}},
                {"KHR_materials_dispersion": {"dispersion": 1}}, {"VENDOR_opaque": {"z": .1}}, {}):
        reject(client, "derive_gltf", **request, materials=[{"index": 0, "extensions": bad}])
        assert not output.exists()
    change = {"index": 0, "extensions": LAYERS, "emissiveFactor": [.1, .2, .3], "metallicFactor": 0}
    result = client.tool("blinder_derive_gltf", {**request, "materials": [change]})[0]
    assert len(result["edited_properties"]) == sum(map(len, LAYERS.values())) + 2
    inventory = inspect(output)
    assert set(inventory["extensions_used"]) == set(LAYERS) and not inventory["extensions_required"]
    assert inventory["page"]["entries"][0]["extensions"] == LAYERS and not inventory["opaque_to_editor"]
    assert unpack(output.read_bytes())[1] == unpack(fixture())[1] and source.read_bytes() == fixture()

    # Test a second edit with preexisting texture info, extras and a required
    # extension. The texture is not interpreted or replaced by factor edits.
    doc, binary = unpack(output.read_bytes())
    coat = "KHR_materials_clearcoat"
    doc["extensionsRequired"] = [coat]
    layer = doc["materials"][0]["extensions"][coat]
    layer.update(clearcoatTexture={"index": 0, "texCoord": 1}, extras={"lot": 17})
    doc["textures"] = [{"source": 0}]
    doc["images"] = [{"uri": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC"
                             "AAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="}]
    src, dst = root / "layer.glb", root / "tuned.glb"
    src.write_bytes(glb(doc, binary[8:]))
    change = {"index": 0, "extensions": {coat: {"clearcoatFactor": .15}}}
    patch = args(src, dst)
    reject(client, "derive_gltf", **patch, materials=[change, change])
    client.tool("blinder_derive_gltf", {**patch, "materials": [change]})
    layer["clearcoatFactor"] = .15
    assert unpack(dst.read_bytes()) == (doc, binary)
    textured, sheen_out = root / "sheen.glb", root / "sheen-tex.glb"
    textured.write_bytes(dst.read_bytes())
    sheen = {"index": 0, "extensions": {"KHR_materials_sheen": {"sheenColorTexture": {"index": 0}}}}
    client.tool("blinder_derive_gltf", {**args(textured, sheen_out), "materials": [sheen]})
    written = unpack(sheen_out.read_bytes())[0]
    assert written["materials"][0]["extensions"]["KHR_materials_sheen"]["sheenColorTexture"] == {"index": 0}
    path = f"/materials/0/extensions/{coat}/clearcoatFactor"
    doc["extensionsUsed"].append("KHR_animation_pointer")
    doc["animations"] = [{"channels": [{"sampler": 0, "target": {"path": "pointer", "extensions": {
        "KHR_animation_pointer": {"pointer": path}}}}], "samplers": [{"input": 0, "output": 1}]}]
    src.write_bytes(glb(doc, binary[8:]))
    reject(client, "derive_gltf", **args(src, root / "conflict.glb"), materials=[change])
    assert not (root / "conflict.glb").exists()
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
            script = Path(__file__).parent / "consumers/gltf_materials.mjs"
            subprocess.run(["node", script, path], check=True)
            # Both a missing and an additional skip must fail before the loader runs.
            for label in ("missing", "extra"):
                doc, chunk = unpack(path.read_bytes())
                layers = doc["materials"][0]["extensions"]
                if label == "missing":
                    doc["extensionsUsed"].remove("KHR_materials_diffuse_roughness")
                    del layers["KHR_materials_diffuse_roughness"]
                else:
                    doc["extensionsUsed"].append("KHR_materials_not_real")
                    layers["KHR_materials_not_real"] = {"factor": 1}
                target = path.with_name(label + ".glb")
                target.write_bytes(glb(doc, chunk[8:]))
                result = subprocess.run(["node", script, target], capture_output=True, text=True)
                assert result.returncode and "Unexpected validator skips:" in result.stderr, result.stderr
