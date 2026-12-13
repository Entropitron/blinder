#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Hand-packed glTF, independent of Blinder's importer and exporter."""

import argparse
import base64
import json
import math
from pathlib import Path
import struct
import subprocess
import tempfile

from agent_e2e_test import McpClient


def pack_scene():
    data, views, accessors = bytearray(), [], []

    def view(payload, **options):
        data.extend(bytes(-len(data) % 4))
        views.append({"buffer": 0, "byteOffset": len(data), "byteLength": len(payload), **options})
        data.extend(payload)
        return len(views) - 1

    def add(kind, count, code=5126, **options):
        accessors.append({"type": kind, "count": count, "componentType": code, **options})
        return len(accessors) - 1

    def track(values, **options):
        return add("VEC3", len(values) // 3, bufferView=view(struct.pack(f"<{len(values)}f", *values)), **options)

    points = [(0, 0), (1, 0), (0, 1), (1, 1), (0, 1), (1, 0)]
    records = b"".join(struct.pack("<6f4B2H", x, y, 0, 0, 0, 1, 51, 102, 153, 255, x*65535, y*65535)
                       for x, y in points)
    v = view(records, target=34962, byteStride=32)
    attrs = {
        "POSITION": add("VEC3", 6, bufferView=v, min=[0, 0, 0], max=[1, 1, 2], sparse={
            "count": 2, "indices": {"bufferView": view(bytes([2, 4])), "componentType": 5121},
            "values": {"bufferView": view(struct.pack("<6f", 0, 1, 2, 0, 1, 2))},
        }),
        "NORMAL": add("VEC3", 6, bufferView=v, byteOffset=12),
        "COLOR_0": add("VEC4", 6, 5121, bufferView=v, byteOffset=24, normalized=True),
        "TEXCOORD_0": add("VEC2", 6, 5123, bufferView=v, byteOffset=28, normalized=True),
    }
    times = add("SCALAR", 2, bufferView=view(struct.pack("<2f", 0, 1)), min=[0], max=[1])
    # Hermite with zero tangents: at t=.25 expect 0.3125, not linear 0.5.
    tracks = [track([0, 0, 0, 2, 0, 0]), track([1, 1, 1, 3, 3, 3]),
              track([0] * 12 + [0, 2, 0] + [0] * 3)]
    doc = {
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": list(range(7))}, {"nodes": [7]}],
        "nodes": [{"name": f"Mode{i}", "mesh": i} for i in range(7)] + [{"camera": 0}],
        "cameras": [{"type": "perspective", "perspective": {"yfov": 1, "znear": .1, "zfar": 20}}],
        "materials": [{"name": "Clay"}],
        "meshes": [{"primitives": [{"mode": i, "attributes": attrs, "material": 0}]} for i in range(7)],
        "animations": [{
            "name": "Sample", "channels": [
                {"sampler": i, "target": {"node": i, "path": path}}
                for i, path in enumerate(["translation", "scale", "translation"])],
            "samplers": [{"input": times, "output": tracks[i], "interpolation": method}
                         for i, method in enumerate(["LINEAR", "STEP", "CUBICSPLINE"])],
        }],
        "buffers": [{"byteLength": len(data)}], "bufferViews": views, "accessors": accessors,
    }
    return doc, bytes(data)


def glb(doc, data, tail=b""):
    def chunk(tag, payload, padding):
        payload += padding * (-len(payload) % 4)
        return struct.pack("<I4s", len(payload), tag) + payload

    chunks = chunk(b"JSON", json.dumps(doc).encode(), b" ") + chunk(b"BIN\0", data, b"\0") + tail
    return struct.pack("<4sII", b"glTF", 2, len(chunks) + 12) + chunks


def fixtures(root):
    doc, data = pack_scene()
    (root / "sample.glb").write_bytes(glb(doc, data))
    (root / "mesh data.bin").write_bytes(data)
    doc["buffers"][0]["uri"] = "mesh%20data.bin"
    (root / "external.gltf").write_text(json.dumps(doc))
    doc["buffers"][0]["uri"] = "data:application/octet-stream;base64," + base64.b64encode(data).decode()
    (root / "inline.gltf").write_text(json.dumps(doc))


def reject(client, name, **args):
    result = client.call("tools/call", {"name": "blinder_" + name, "arguments": args})["result"]
    assert result["isError"], result


def check_layouts(client, root):
    def read(path, index, **args):
        return client.tool("blinder_read_gltf_accessor", {"filepath": str(path), "index": index, **args})[0]

    for name in ("sample.glb", "external.gltf", "inline.gltf"):
        path = root / name
        report, _ = client.tool("blinder_inspect_gltf", {"filepath": str(path), "section": "meshes",
                                                       "start": 2, "limit": 3, "resources": True})
        assert report["counts"]["scenes"] == 2 and report["page"]["next"] == 5
        assert [m["primitives"][0]["mode"] for m in report["page"]["entries"]] == [2, 3, 4]
        assert read(path, 0, start=1, limit=3)["values"] == [[1, 0, 0], [0, 1, 2], [1, 1, 0]]
        assert read(path, 0, start=4)["values"] == [[0, 1, 2], [1, 0, 0]]
        assert read(path, 1, start=5)["values"] == [[0, 0, 1]]
        assert read(path, 2, raw=True)["values"] == [[51, 102, 153, 255]] * 6
        assert read(path, 2)["values"] == [[.2, .4, .6, 1]] * 6
        assert read(path, 3, start=2, limit=2)["values"] == [[0, 1], [1, 1]]
        assert read(path, 4, limit=1)["next"] == 1 and read(path, 4, start=1)["next"] is None
        assert read(path, 7)["values"][4] == [0, 2, 0]
        probe = {"filepath": str(path), "node": 2, "vertices": [4, 1, 2, 1], "seconds": [.25, -1, 2, .25]}
        result = client.tool("blinder_sample_gltf_vertices", {**probe, "animation": 0})[0]
        assert result["vertices"] == probe["vertices"] and result["seconds"] == probe["seconds"]
        assert result["positions"] == [[[0, 1+y, 2], [1, y, 0], [0, 1+y, 2], [1, y, 0]]
                                      for y in (.3125, 0, 2, .3125)]
        assert client.tool("blinder_sample_gltf_vertices", probe)[0]["positions"] == [result["positions"][1]] * 4
        for invalid in ({"node": 7}, {"primitive": 1}, {"vertices": [6]}, {"vertices": []},
                        {"instance": 0}, {"animation": 1}, {"seconds": [0]*256, "vertices": [0]*65}):
            reject(client, "sample_gltf_vertices", **{**probe, **invalid})
        assert report["sparse_interleaved"] == [0]
        target = root / ("dense-" + name)
        result, _ = client.tool("blinder_derive_gltf", {
            "filepath": str(path), "expected_sha256": report["sha256"], "output": str(target),
            "dense_sparse": True, "strict": True, "expected_resources": report["resource_sha256"],
            "nodes": [{"index": 3, "translation": [3, 2, 1]}],
            "materials": [{"index": 0, "roughnessFactor": .375}],
        })
        assert result["expanded_accessors"] == [0]
        assert result["edited_properties"] == ["/materials/0/pbrMetallicRoughness/roughnessFactor",
                                               "/nodes/3/translation"]
        for i in range(8):
            assert read(path, i, raw=True) == read(target, i, raw=True)

    path = root / "layout.glb"
    for dim, code, fmt in [(2, 5121, "B"), (3, 5120, "b"), (3, 5123, "H"), (3, 5122, "h"), (4, 5126, "f")]:
        count = dim * dim
        padding = b"\xff" * (-struct.calcsize(fmt) * dim % 4)
        blob = padding.join(struct.pack(f"<{dim}{fmt}", *range(i, i+dim)) for i in range(0, 2*count, dim))
        layout = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": len(blob)}],
                  "bufferViews": [{"buffer": 0, "byteLength": len(blob)}],
                  "accessors": [{"bufferView": 0, "type": f"MAT{dim}", "componentType": code, "count": 2}]}
        path.write_bytes(glb(layout, blob))
        assert read(path, 0)["values"] == [list(range(count)), list(range(count, 2*count))]

    doc, data = pack_scene()
    del doc["accessors"][0]["bufferView"]
    del doc["animations"]
    path.write_bytes(glb(doc, data))
    assert read(path, 0, start=2, limit=2)["values"] == [[0, 1, 2], [0, 0, 0]]
    doc["accessors"][1] = {"type": "SCALAR", "componentType": 5120, "count": 3, "normalized": True,
                           "bufferView": len(doc["bufferViews"])}
    doc["bufferViews"].append({"buffer": 0, "byteLength": 3, "byteOffset": len(data)})
    doc["buffers"][0]["byteLength"] += 3
    path.write_bytes(glb(doc, data + bytes([128, 129, 127])))
    assert read(path, 1)["values"] == [[-1], [-1], [1]]

    for args in ({"start": -1}, {"start": 6}, {"limit": 1025}, {"limit": 0}):
        reject(client, "read_gltf_accessor", filepath=str(path), index=0, **args)
    doc, data = pack_scene()
    offset = doc["bufferViews"][1]["byteOffset"]
    for indices in (b"\2\2", b"\4\2", b"\2\6"):
        path.write_bytes(glb(doc, data[:offset] + indices + data[offset+2:]))
        reject(client, "read_gltf_accessor", filepath=str(path), index=0)
    for changes in ({"byteStride": 10}, {"byteLength": 12}, {"byteOffset": 3},
                    {"extensions": {"EXT_meshopt_compression": {}}}):
        doc, data = pack_scene()
        doc["bufferViews"][0].update(changes)
        path.write_bytes(glb(doc, data))
        reject(client, "read_gltf_accessor", filepath=str(path), index=0)
    path = root / "bad.gltf"
    doc, _ = pack_scene()
    (root / "short.bin").write_bytes(b"x")
    for uri in ("short.bin", "../escape.bin", "https://example.invalid/a", "file:///a"):
        doc["buffers"][0]["uri"] = uri
        path.write_text(json.dumps(doc))
        reject(client, "read_gltf_accessor", filepath=str(path), index=0)


def check_vertex_probes(client, root):
    """A sparse position with five active joints, two sets and an off-axis parent."""
    path = root / "probes.glb"
    doc, blob = pack_scene()
    doc.pop("animations")
    doc["scenes"] = [{"nodes": [0, 1]}]
    doc["nodes"] = [{"mesh": 0, "skin": 0}, {
        "matrix": [0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1, 0, 8, 2, 0, 1],
        "children": [2, 3, 4, 5, 6],
    }] + [{"translation": [i, 0, 0]} for i in range(5)]
    doc["meshes"] = doc["meshes"][:1]
    doc["skins"] = [{"joints": [2, 3, 4, 5, 6]}]
    attrs = doc["meshes"][0]["primitives"][0]["attributes"]
    # All five joint influences have equal normalized weight (51 / 255).
    for key, values in (("JOINTS_0", [0, 1, 2, 3]), ("WEIGHTS_0", [51]*4),
                        ("JOINTS_1", [4, 0, 0, 0]), ("WEIGHTS_1", [51, 0, 0, 0])):
        attrs[key] = len(doc["accessors"])
        doc["accessors"].append({"type": "VEC4", "componentType": 5121, "count": 6,
                                 "normalized": key.startswith("WEIGHTS"), "bufferView": len(doc["bufferViews"])})
        doc["bufferViews"].append({"buffer": 0, "byteOffset": len(blob), "byteLength": 24, "target": 34962})
        blob += bytes(values * 6)
    doc["buffers"][0]["byteLength"] = len(blob)
    path.write_bytes(glb(doc, blob))
    args = {"filepath": str(path), "node": 0, "vertices": [2, 0], "seconds": [0]}
    result = client.tool("blinder_sample_gltf_vertices", args)[0]
    assert result["positions"] == [[[7, 4, 2], [8, 4, 0]]], result
    for invalid in (blob[:-48] + bytes([5]) + blob[-47:], blob[:-72] + bytes(24) + blob[-48:-24] + bytes(24)):
        path.write_bytes(glb(doc, invalid))
        reject(client, "sample_gltf_vertices", **args)
    for change in ({"children": [1]}, {"children": [3]}, {"rotation": [0, 0, 0, 0]}):
        doc["nodes"][2] = change
        path.write_bytes(glb(doc, blob))
        reject(client, "sample_gltf_vertices", **args)
    doc["nodes"][2] = {}
    doc["skins"][0]["inverseBindMatrices"] = 0
    path.write_bytes(glb(doc, blob))
    reject(client, "sample_gltf_vertices", **args)
    del doc["skins"][0]["inverseBindMatrices"], attrs["JOINTS_1"]
    path.write_bytes(glb(doc, blob))
    reject(client, "sample_gltf_vertices", **args)


def check_edits(client, root):
    source = root / "external.gltf"
    target = root / "copy.gltf"
    image = root / "image.png"
    image.write_bytes(b"original")
    doc = json.loads(source.read_text())
    doc["images"] = [{"uri": "image.png"}]
    source = root / "linked.gltf"
    source.write_text(json.dumps(doc))
    inventory = client.tool("blinder_inspect_gltf", {"filepath": str(source), "resources": True})[0]
    assert sorted(inventory["resource_sha256"]) == ["image.png", "mesh%20data.bin"]
    args = {"filepath": str(source), "output": str(target), "expected_sha256": inventory["sha256"],
            "strict": True, "nodes": [{"index": 3, "rotation": [1, 0, 0, 0]}]}
    reject(client, "derive_gltf", **args)
    args["expected_resources"] = inventory["resource_sha256"]
    for resource in (image, root / "mesh data.bin", source):
        original = resource.read_bytes()
        resource.write_bytes(original + b" ")
        reject(client, "derive_gltf", **args)
        resource.write_bytes(original)
        assert not target.exists()
    client.tool("blinder_derive_gltf", args)
    doc["nodes"][3]["rotation"] = [1, 0, 0, 0]
    assert json.loads(target.read_text()) == doc
    reject(client, "derive_gltf", **args)  # no replacement

    doc, data = pack_scene()
    doc["extensionsUsed"] = ["VENDOR_test", "KHR_animation_pointer"]
    doc["extensions"] = {"VENDOR_test": {"order": [4, 1, 0]}}
    doc["nodes"][6]["matrix"] = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    doc["animations"][0]["channels"].append({"sampler": 0, "target": {
        "path": "pointer", "extensions": {"KHR_animation_pointer": {"pointer": "/materials/0/emissiveFactor"}},
    }})
    # Cross the streaming writer's copy boundary with an unknown vendor chunk.
    payload = bytes(range(256)) * 4096 + b"abcd"
    suffix = struct.pack("<I4s", len(payload), b"TEST") + payload
    source = root / "vendor.glb"
    source.write_bytes(glb(doc, data, suffix))
    before = source.read_bytes()
    target = root / "vendor-copy.glb"
    inventory = client.tool("blinder_inspect_gltf", {"filepath": str(source)})[0]
    assert inventory["opaque_to_editor"] == ["VENDOR_test"]
    assert "/materials/0/emissiveFactor" in inventory["animated_paths"]
    args = {"filepath": str(source), "output": str(target), "expected_sha256": inventory["sha256"]}
    valid = {"index": 4, "scale": [1, 2, 1]}
    for invalid in [
        {"strict": True, "nodes": [valid]}, {"nodes": [valid, valid]},
        {"nodes": [{"index": 0, "translation": [0, 1, 0]}]},
        {"nodes": [{"index": 6, "scale": [1, 1, 1]}]},
        {"nodes": [{"index": 3, "rotation": [0, 0, 0, 0]}]},
        {"materials": [{"index": 0, "emissiveFactor": [1, 1, 1]}]},
    ]:
        reject(client, "derive_gltf", **args, **invalid)
        assert not target.exists()
    client.tool("blinder_derive_gltf", {**args, "nodes": [valid]})
    assert source.read_bytes() == before
    after = target.read_bytes()
    offset = 20 + struct.unpack_from("<I", after, 12)[0]
    doc["nodes"][4]["scale"] = [1, 2, 1]
    assert json.loads(after[20:offset]) == doc
    assert after[offset:] == before[20 + struct.unpack_from("<I", before, 12)[0]:]


def check_instances(client, root):
    source, target = root / "plant.glb", root / "field.glb"
    source.write_bytes(glb({
        "asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "scene": 0,
        "nodes": [{"translation": [5, 1, -3], "children": [1]}, {"name": "Leaf", "mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "type": "VEC3", "count": 3,
                       "min": [0, 0, 0], "max": [1, 2, 3]}],
        "buffers": [{"byteLength": 36}], "bufferViews": [{"buffer": 0, "byteLength": 36, "target": 34962}],
    }, struct.pack("<9f", 0, 0, 0, 1, 2, 0, 0, 1, 3)))
    doc = client.tool("blinder_inspect_gltf", {"filepath": str(source)})[0]
    copies = [{"id": f"plant.{i}", "translation": [i % 64, 0, i // 64]} for i in range(4096)]
    # The furthest instance is in the next transform block and uses nonuniform scale.
    copies.append({"id": "edge", "translation": [90, 0, 90], "rotation": [0, .5**.5, 0, .5**.5],
                   "scale": [2, 3, 4]})
    args = {"filepath": str(source), "output": str(target), "expected_sha256": doc["sha256"], "strict": True}
    reject(client, "derive_gltf", **args, nodes=[{"index": 1, "instances": copies[:1] * 2}])
    client.tool("blinder_derive_gltf", {**args, "nodes": [{"index": 1, "instances": copies}]})
    report = client.tool("blinder_analyze_realtime", {"filepath": str(target)})[0]
    assert report["geometry"]["draws"] == 1 and report["geometry"]["triangles"] == 4097
    assert report["instancing"]["gpu_instances"] == 4097
    probe = {"filepath": str(target), "node": 1, "vertices": [2, 1, 0], "seconds": [0]}
    reject(client, "sample_gltf_vertices", **probe)
    reject(client, "sample_gltf_vertices", **probe, instance=4097)
    edge = client.tool("blinder_sample_gltf_vertices", {**probe, "instance": 4096})[0]
    assert edge["space"] == "gltf_world" and edge["up_axis"] == "Y" and edge["unit"] == "m"
    for point, expected in zip(edge["positions"][0], [[107, 4, 87], [95, 7, 85], [95, 1, 87]], strict=True):
        assert math.dist(point, expected) < 1e-6, point
    ref = {"filepath": str(source), "node": 1}
    copy = {"filepath": str(target), "node": 1}
    query = {"reference": ref, "seconds": [0], "max_distance": 1}
    for invalid in (copy, dict(copy, instance=4097), dict(ref, instance=0)):
        reject(client, "compare_gltf_lod", **query, candidate=invalid)
    # Instance 1 is displaced exactly one metre. The two triangles have
    # the same shape, so registering them before measurement would hide it.
    query["candidate"] = dict(copy, instance=1)
    result = client.tool("blinder_compare_gltf_lod", query)[0]
    assert result["passed"] and result["samples"] == 14 and result["max_distance"] == 1, result
    assert not client.tool("blinder_compare_gltf_lod", dict(query, max_distance=.999))[0]["passed"]


def check_lod_interior(client, root):
    # Four identical vertices. Flipping just the diagonal puts the new
    # edge midpoint 0.5 / sqrt(2) metres from either original face.
    def patch(name, indices, scale=1):
        positions = struct.pack("<12f", 0, 0, 0, 1, 0, 0, 1, 1, 1, 0, 1, 0)
        path = root / f"{name}.glb"
        path.write_bytes(glb({
            "asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "scene": 0,
            "nodes": [{"mesh": 0, "translation": [1e7, 0, 0], "scale": [scale] * 3}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
            "accessors": [{"bufferView": 0, "componentType": 5126, "type": "VEC3", "count": 4,
                           "min": [0, 0, 0], "max": [1, 1, 1]},
                          {"bufferView": 1, "componentType": 5121, "type": "SCALAR", "count": len(indices)}],
            "buffers": [{"byteLength": len(positions) + len(indices)}],
            "bufferViews": [{"buffer": 0, "byteLength": len(positions)},
                            {"buffer": 0, "byteOffset": len(positions), "byteLength": len(indices)}],
        }, positions + bytes(indices)))
        return {"filepath": str(path), "node": 0}

    query = {"reference": patch("ridge", [0, 1, 2, 0, 2, 3]), "seconds": [0], "max_distance": .3}
    reject(client, "compare_gltf_lod", **query, candidate=patch("collapsed", [0, 1, 2], 0))
    query["candidate"] = patch("valley", [1, 1, 1, 0, 1, 3, 1, 2, 3])
    report = client.tool("blinder_compare_gltf_lod", query)[0]
    assert not report["passed"] and report["samples"] == 22, report
    peak = report["worst"]
    assert peak["probe"] == "edge" and peak["vertices"] == [1, 3], peak
    assert peak["direction"] == "candidate_to_reference"
    assert peak["position"] == [1e7 + .5, .5, 0]
    assert abs(peak["distance"] - .5 / math.sqrt(2)) < 1e-6
    assert abs(math.dist(peak["position"], peak["nearest"]) - peak["distance"]) < 1e-6


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        fixtures(root)
        client = McpClient(args.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            check_layouts(client, root)
            check_vertex_probes(client, root)
            check_edits(client, root)
            check_instances(client, root)
            check_lod_interior(client, root)
        finally:
            client.close()
        doc, data = pack_scene()
        del doc["animations"]
        static = root / "bounds.glb"
        static.write_bytes(glb(doc, data))
        subprocess.run([args.binary, "--python-exit-code", "1", "--python-expr",
                        f"from blinder import world; b = world._measure_file({str(static)!r}); "
                        "assert b['min'] == [0, 0, 0] and b['max'] == [1, 1, 2], b; "
                        f"import numpy as np; b = world._measure_file({str(root / 'field.glb')!r}); "
                        "assert np.allclose(b['min'], [5, 1, -3]) and np.allclose(b['max'], [107, 7, 87]), b"],
                       check=True)
        if args.consumers:
            subprocess.run(["node", Path(__file__).parent / "consumers/gltf_core.mjs", root], check=True)
    print("glTF core ok")


if __name__ == "__main__":
    main()
