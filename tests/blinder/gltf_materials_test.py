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
            expected = "KHR_materials_diffuse_roughness"

            def skipped_names(target, factors=False):
                command = ["node", script, target]
                if factors:
                    command.append("--factors")
                completed = subprocess.run(command, capture_output=True, text=True)
                assert completed.returncode == 0, completed.stderr
                report = json.loads(next(line for line in completed.stdout.splitlines() if line.startswith("{")))
                doc, _ = unpack(Path(target).read_bytes())
                names = []
                for pointer in report["unsupported"]:
                    value = doc
                    for part in pointer.strip("/").split("/"):
                        value = value[int(part) if part.isdigit() else part]
                    names.append(value)
                return names

            assert skipped_names(path, factors=True) == [expected]
            doc, chunk = unpack(path.read_bytes())
            missing = json.loads(json.dumps(doc))
            missing["extensionsUsed"].remove(expected)
            del missing["materials"][0]["extensions"][expected]
            added = json.loads(json.dumps(doc))
            added["extensionsUsed"].append("KHR_materials_not_real")
            added["materials"][0]["extensions"]["KHR_materials_not_real"] = {"factor": 1}
            payloads = {"missing": missing, "extra": added}
            for label, edited in payloads.items():
                target = path.with_name(label + ".glb")
                target.write_bytes(glb(edited, chunk[8:]))
                payloads[label] = skipped_names(target)
            assert payloads["missing"] == []
            assert payloads["extra"] == [expected, "KHR_materials_not_real"]
