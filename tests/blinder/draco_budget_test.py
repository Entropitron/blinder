#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Measure compressed geometry, including repeated draws and unreadable controls."""

import copy
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from agent_e2e_test import McpClient
from gltf_basisu_test import parse_glb
from gltf_core_test import glb, reject


CODEC = "KHR_draco_mesh_compression"


def check(binary, root):
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        source = root / "source.glb"
        client.tool("blinder_compile_scene", {"clear": True, "spec": {"schema_version": "1.0", "objects": [
            {"name": "Panel", "kind": "mesh", "verts": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
             "faces": [[0, 1, 2], [0, 2, 3]]},
        ]}})
        client.tool("blinder_export_asset", {"filepath": str(source), "profile": "gltf_draco", "qa_enabled": False})
        doc, data = parse_glb(source)
        assert CODEC in doc["extensionsRequired"]
        prim = doc["meshes"][0]["primitives"][0]
        position = prim["attributes"]["POSITION"]
        doc["nodes"].append({"mesh": 0, "translation": [10, 0, 0]})
        doc["scenes"][0]["nodes"].append(len(doc["nodes"]) - 1)
        path = root / "pair.glb"
        path.write_bytes(glb(doc, data))

        def analyze(limit):
            return client.tool("blinder_analyze_realtime", {
                "filepath": str(path), "budgets": {"max_visible_triangles": limit},
            })[0]

        report = analyze(4)
        assert report["ok"] and report["geometry"]["visible_triangles"] == 4, report
        assert CODEC not in report["limits"]["undecoded"]
        assert not analyze(3)["ok"]
        # Some exporters reuse descriptors for different compressed streams.
        shared = copy.deepcopy(doc)
        second = copy.deepcopy(prim)
        shared["meshes"][0]["primitives"].append(second)
        view = prim["extensions"][CODEC]["bufferView"]
        second["extensions"][CODEC]["bufferView"] = len(shared["bufferViews"])
        shared["bufferViews"].append(dict(doc["bufferViews"][view]))
        shared_path = root / "shared.glb"
        shared_path.write_bytes(glb(shared, data))
        args = {"filepath": str(shared_path), "index": prim["indices"], "start": 2, "limit": 3}
        reject(client, "read_gltf_accessor", **args)
        reject(client, "read_gltf_accessor", mesh=0, **args)
        pages = [client.tool("blinder_read_gltf_accessor", {**args, "mesh": 0, "primitive": i})[0]
                 for i in range(2)]
        assert pages[0] == pages[1] and len(pages[0]["values"]) == 3

        # A projection reads the exported transforms, independently of the live scene.
        projection = {"projection": [[10, 0, 0, 1], [0, 10, 0, 1], [0, 0, 0, 1]],
                      "resolution": [120, 12], "output": str(root / "panels.png"), "gltf_path": str(path)}
        reject(client, "project_silhouette", targets=["Panel"], **projection)
        mask, _ = client.tool("blinder_project_silhouette", projection)
        assert mask["foreground_pixels"] == 200, mask
        # Replace the translated node with two GPU instances. The first
        # instance must compose with its parent, not erase its translation.
        copies = copy.deepcopy(doc)
        extension = "EXT_mesh_gpu_instancing"
        for key in ("extensionsUsed", "extensionsRequired"):
            copies[key].append(extension)
        copies["nodes"][-1]["extensions"] = {
            extension: {"attributes": {"TRANSLATION": len(copies["accessors"])}},
        }
        translations = struct.pack("<6f", -5, 0, 0, 0, 0, 0)
        copies["accessors"].append({"bufferView": len(copies["bufferViews"]), "componentType": 5126,
                                    "type": "VEC3", "count": 2})
        copies["bufferViews"].append({"buffer": 0, "byteOffset": len(data), "byteLength": len(translations)})
        copies["buffers"][0]["byteLength"] = len(data) + len(translations)
        path.write_bytes(glb(copies, data + translations))
        projection["output"] = str(root / "instances.png")
        assert client.tool("blinder_project_silhouette", projection)[0]["foreground_pixels"] == 300
        assert analyze(6)["geometry"]["visible_triangles"] == 6 and not analyze(5)["ok"]
        copies["meshes"][0]["primitives"].append({"attributes": {"NORMAL": position}})
        path.write_bytes(glb(copies, data + translations))
        projection["output"] = str(root / "incomplete.png")
        reject(client, "project_silhouette", **projection)
        path.write_bytes(glb(doc, data))
        optional = root / "optional.glb"
        optional.write_bytes(glb(dict(doc, extensionsRequired=[]), data))
        subprocess.run([binary, "--python-exit-code", "1", "--python-expr",
                        "from blinder.world import _measure_file; "
                        f"box = _measure_file({str(path)!r}); "
                        "assert box['known'] and abs(box['max'][0]-11)<1e-5 and abs(box['min'][0])<1e-5, box; "
                        f"assert _measure_file({str(optional)!r})['reason']=='compression'"], check=True)
        for change in ({"count": 5}, {"type": "VEC2"}, {"count": 100000000}):
            bad = copy.deepcopy(doc)
            bad["accessors"][position].update(change)
            path.write_bytes(glb(bad, data))
            reject(client, "read_gltf_accessor", filepath=str(path), index=position)
            failed = analyze(4)
            assert failed["geometry"]["visible_triangles"] is None and not failed["ok"], failed
            assert CODEC in failed["limits"]["undecoded"]
        bad = copy.deepcopy(doc)
        alias = bad["meshes"][0]["primitives"][0]
        alias["attributes"]["NORMAL"] = position
        alias["extensions"][CODEC]["attributes"]["NORMAL"] = 99
        path.write_bytes(glb(bad, data))
        reject(client, "read_gltf_accessor", filepath=str(path), index=position)
    finally:
        client.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(sys.argv[1], Path(tmp))
