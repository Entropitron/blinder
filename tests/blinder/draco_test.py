#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read a native Draco export directly and compare paged views with Three's Draco WASM decoder."""

import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile

from agent_e2e_test import McpClient


def check(client, path, consumers):
    def read(index, start=0, limit=1024):
        return client.tool("blinder_read_gltf_accessor", {
            "filepath": str(path), "index": index, "raw": True, "start": start, "limit": limit,
        })[0]

    doc = client.tool("blinder_inspect_gltf", {"filepath": str(path), "section": "meshes"})[0]
    assert "KHR_draco_mesh_compression" in doc["extensions_used"]
    assert "KHR_draco_mesh_compression" in doc["extensions_required"]
    prim = doc["page"]["entries"][0]["primitives"][0]
    assert prim["mode"] == 4 and prim["indices"] is not None
    attrs = prim["attributes"]
    draco = prim["extensions"]["KHR_draco_mesh_compression"]["attributes"]
    assert all(name in attrs and name in draco for name in ("POSITION", "NORMAL", "TEXCOORD_0"))
    accessors = client.tool("blinder_inspect_gltf", {
        "filepath": str(path), "section": "accessors", "limit": 16,
    })[0]["page"]["entries"]
    for index in (*attrs.values(), prim["indices"]):
        assert "bufferView" not in accessors[index]

    def paged(index):
        count = read(index, limit=1)["count"]
        limit = 1024 if count > 1024 else max(1, count // 2)
        last = (count - 1) // limit * limit
        tail = read(index, last, limit)
        assert tail["start"] == last and tail["next"] is None and tail["values"]
        result = []
        start = 0
        while True:
            page = read(index, start, limit)
            assert page["start"] == start and page["values"]
            result.extend(page["values"])
            if page["next"] is None:
                break
            assert page["next"] == len(result) < count
            start = page["next"]
        assert len(result) == count > limit and result[last:] == tail["values"]
        window = min(50, count - 1)
        at = min(1000, count - window)
        assert read(index, at, window)["values"] == result[at:at + window]
        assert read(index, 0, 1)["values"] == result[:1]
        return result

    positions = paged(attrs["POSITION"])
    normals = paged(attrs["NORMAL"])
    texcoords = paged(attrs["TEXCOORD_0"])
    indices = paged(prim["indices"])
    assert all(abs(math.hypot(*p) - 1) < .002 for p in positions)
    assert len(indices) % 3 == 0 and all(0 <= i[0] < len(positions) for i in indices)
    assert any(abs(c) > .1 for normal in normals for c in normal)
    vertices = [len(positions) - 1, 0, 51, 1, 1024, 51]
    probes = client.tool("blinder_sample_gltf_vertices", {
        "filepath": str(path), "node": 0, "vertices": vertices, "seconds": [0],
    })[0]
    assert probes["vertices"] == vertices
    assert probes["positions"] == [[positions[i] for i in vertices]]
    if not consumers:
        return
    subprocess.run(["node", Path(__file__).parent / "consumers/draco.mjs", path.parent], check=True)
    expected = json.loads((path.parent / "expected.json").read_text())
    for key, values in (("positions", positions), ("normals", normals),
                        ("texcoords", texcoords), ("indices", indices)):
        want = expected[key]
        assert len(values) == len(want)
        for i, (got, row) in enumerate(zip(values, want)):
            if key == "indices":
                assert got == row, (key, i, got, row)
            else:
                assert len(got) == len(row) and all(abs(a - b) <= 1e-5 for a, b in zip(got, row)), (
                    key, i, got, row
                )
    print("draco", len(positions), "vertices match Three.js")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "native.glb"
        subprocess.run([args.binary, "--python-exit-code", "1", "--python-expr",
                        "import blinder; sphere = blinder.create_uv_sphere('Ball', segments=32, rings=16, radius=1); "
                        f"blinder.export_asset({str(path)!r}, profile='gltf_draco', targets=[sphere], qa_enabled=False)"],
                       check=True)
        client = McpClient(args.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            check(client, path, args.consumers)
        finally:
            client.close()
    print("draco ok")
