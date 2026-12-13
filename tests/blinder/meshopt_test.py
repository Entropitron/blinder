#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read a native export independently and compare decoded views with meshoptimizer WASM."""

import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile

from agent_e2e_test import McpClient
from gltf_core_test import reject


def check(client, path, consumers):
    def read(file, index, start=0):
        return client.tool("blinder_read_gltf_accessor", {
            "filepath": str(file), "index": index, "raw": True, "start": start, "limit": 1024,
        })[0]

    doc = client.tool("blinder_inspect_gltf", {"filepath": str(path), "section": "meshes"})[0]
    assert "EXT_meshopt_compression" in doc["extensions_used"]
    prim = doc["page"]["entries"][0]["primitives"][0]
    pos = prim["attributes"]["POSITION"]
    positions = read(path, pos)["values"]
    assert len(positions) > 100 and all(abs(math.hypot(*p) - 1) < .002 for p in positions)
    vertices = [len(positions)-1, 0, 51, 1]
    probes = client.tool("blinder_sample_gltf_vertices", {
        "filepath": str(path), "node": 0, "vertices": vertices, "seconds": [0],
    })[0]
    assert probes["positions"] == [[positions[i] for i in vertices]]
    report = client.tool("blinder_analyze_realtime", {
        "filepath": str(path), "budgets": {"max_visible_triangles": 960},
    })[0]
    assert report["ok"] and report["geometry"]["visible_triangles"] == 960, report
    assert "EXT_meshopt_compression" not in report["limits"]["undecoded"]
    if not consumers:
        return
    root = path.parent
    subprocess.run(["node", Path(__file__).parent / "consumers/meshopt.mjs", root], check=True)
    expected = json.loads((root / "expected.json").read_text())
    for key, index in (("positions", pos), ("indices", prim["indices"])):
        result = []
        while True:
            page = read(path, index, len(result))
            result.extend(page["values"])
            if page["next"] is None:
                break
        assert result == expected.pop(key), key
    for codec, arrays in expected.items():
        file = root / (codec + ".gltf")
        for i, array in enumerate(arrays):
            values = read(file, i)["values"]
            assert values == array, (codec, i, values, array)
        for change in ({"mode": "TRIANGLES"}, {"byteLength": 1000000}, {"filter": "QUATERNION"},
                       {"filter": "UNDEFINED"}, {"count": -1}):
            doc = json.loads(file.read_text())
            doc["bufferViews"][0]["extensions"][codec].update(change)
            bad = root / "bad.gltf"
            bad.write_text(json.dumps(doc))
            reject(client, "read_gltf_accessor", filepath=str(bad), index=0)
        print(codec, len(arrays), "streams match WASM")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "native.glb"
        subprocess.run([args.binary, "--python-exit-code", "1", "--python-expr",
                        "import blinder; sphere = blinder.create_uv_sphere('Ball', segments=32, rings=16, radius=1); "
                        f"blinder.export_asset({str(path)!r}, profile='gltf_meshopt', targets=[sphere], qa_enabled=False); "
                        f"from blinder import world; box = world._measure_file({str(path)!r}); "
                        "assert box['known'] and max(abs(p-1) for p in box['max']) < .002, box; "
                        f"blinder.clear_scene(); blinder.import_asset({str(path)!r}); "
                        "assert sum(len(m.vertices) for m in blinder.data.meshes if m.users) > 100"],
                       check=True)
        client = McpClient(args.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            check(client, path, args.consumers)
        finally:
            client.close()
    print("meshopt ok")
