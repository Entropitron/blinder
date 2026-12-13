#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bake a trusted point cell and check positions, normals, colors, and draws."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from agent_e2e_test import McpClient


def session(binary):
    client = McpClient(binary, "--no-python")
    client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
    return client


def reject(client, _world, args):
    reply = client.call("tools/call", {"name": "blinder_build_cell_hlod", "arguments": args})
    assert reply["result"]["isError"], reply["result"]
    return json.loads(reply["result"]["content"][0]["text"])["error"]


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def repack(doc, binary):
    text = json.dumps(doc, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    binary += b"\0" * (-len(binary) % 4)
    body = struct.pack("<I4s", len(text), b"JSON") + text + struct.pack("<I4s", len(binary), b"BIN\0") + binary
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def glb_parts(path):
    data = Path(path).read_bytes()
    assert data[:4] == b"glTF"
    length, tag = struct.unpack_from("<I4s", data, 12)
    doc = json.loads(data[20:20 + length])
    start = 20 + length
    size, tag = struct.unpack_from("<I4s", data, start)
    blob = data[start + 8:start + 8 + size]
    return doc, blob


def values(doc, blob, index):
    acc = doc["accessors"][index]
    view = doc["bufferViews"][acc["bufferView"]]
    kind = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[acc["type"]]
    row = struct.Struct("<" + str(kind) + {5123: "H", 5125: "I", 5126: "f"}[acc["componentType"]])
    stride = view.get("byteStride", row.size)
    base = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    return [row.unpack_from(blob, base + i * stride) for i in range(acc["count"])]


def pack_probe():
    positions = struct.pack("<18f", 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 1, 1, 0, 0, 2)
    a = math.sqrt(.5)
    normals = struct.pack("<18f", *([a, a, 0] * 3 + [0, 0, 1] * 3))
    indices = struct.pack("<6H", 0, 1, 2, 0, 1, 2)
    blob = positions + normals + indices
    views = [
        {"buffer": 0, "byteOffset": 0, "byteLength": len(positions), "target": 34962},
        {"buffer": 0, "byteOffset": len(positions), "byteLength": len(normals), "target": 34962},
        {"buffer": 0, "byteOffset": len(positions + normals), "byteLength": len(indices), "target": 34963},
    ]
    accessors = [
        {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3", "min": [0, 0, 0], "max": [1, 1, 0]},
        {"bufferView": 0, "byteOffset": 36, "componentType": 5126, "count": 3, "type": "VEC3", "min": [0, 0, 1], "max": [0, 1, 2]},
        {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3"},
        {"bufferView": 1, "byteOffset": 36, "componentType": 5126, "count": 3, "type": "VEC3"},
        {"bufferView": 2, "componentType": 5123, "count": 3, "type": "SCALAR"},
        {"bufferView": 2, "byteOffset": 6, "componentType": 5123, "count": 3, "type": "SCALAR"},
    ]
    red = {"pbrMetallicRoughness": {"baseColorFactor": [1, 0, 0, 1], "metallicFactor": 0, "roughnessFactor": 0.25}}
    blue = {"pbrMetallicRoughness": {"baseColorFactor": [0, 0, 1, 1], "metallicFactor": 0, "roughnessFactor": 0.75}}
    doc = {
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0, 1]}],
        "nodes": [{"mesh": 0, "scale": [-2, 1, 1]}, {"mesh": 1}],
        "materials": [red, blue],
        "meshes": [
            {"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 2}, "indices": 4, "material": 0}]},
            {"primitives": [{"attributes": {"POSITION": 1, "NORMAL": 3}, "indices": 5, "material": 1}]},
        ],
        "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": len(blob)}],
    }
    return repack(doc, blob)


def cell_key(world, layout):
    manifest = json.loads((world / "world.json").read_text())
    found = [entry["key"] for entry in manifest["cells"] if entry["usd_layout"] == layout]
    assert len(found) == 1, manifest["cells"]
    return found[0]


def signature(body):
    payload = {key: value for key, value in body.items() if key != "signature"}
    return hashlib.sha256(canonical(payload)).hexdigest()


def triangles_of(doc, blob):
    out = []
    for primitive in doc["meshes"][0]["primitives"]:
        attrs = primitive["attributes"]
        points = values(doc, blob, attrs["POSITION"])
        norms = values(doc, blob, attrs["NORMAL"])
        idx = [i for i, in values(doc, blob, primitive["indices"])]
        color = values(doc, blob, attrs["COLOR_0"]) if "COLOR_0" in attrs else None
        factor = doc["materials"][primitive["material"]]["pbrMetallicRoughness"]["baseColorFactor"]
        out.append(([points[i] for i in idx], [norms[i] for i in idx], [color[i] for i in idx] if color else None, factor))
    return out


def same_triangle(got, expected):
    return any(all(math.dist(got[(j + shift) % 3], expected[j]) < 1e-5 for j in range(3)) for shift in range(3))


def check_manifest(report, world):
    raw = (world / "hlod.json").read_bytes()
    written = json.loads(raw)
    assert "manifest_sha256" not in written
    assert report["manifest_sha256"] == hashlib.sha256(raw).hexdigest()
    assert written["signature"] == signature(written) == report["signature"]
    assert report["output_sha256"] == hashlib.sha256((world / "hlod.glb").read_bytes()).hexdigest()
    counts = report["counts"]
    covered = []
    for placement in report["placements"]:
        for span in placement["triangles"]:
            covered.append((span["draw"], span["start"], span["count"]))
    assert sum(span[2] for span in covered) == counts["triangles"]
    by_draw = {}
    for draw, start, count in covered:
        by_draw.setdefault(draw, []).append((start, count))
    assert set(by_draw) == set(range(counts["draws"]))
    for spans in by_draw.values():
        cursor = 0
        for start, count in sorted(spans):
            assert start == cursor and count > 0
            cursor += count
    return written


def check_probe(client, root, usdz):
    probe = root / "probe.glb"
    probe.write_bytes(pack_probe())
    world = root / "mirror"
    instance = {"id": "mirror", "prototype": "probe", "position": [10, 0, 0], "yaw_degrees": 90, "scale": 2}
    report, _ = client.tool("blinder_compile_world", {
        "output_dir": str(world), "point_instancing": True, "cell_size": 32,
        "prototypes": {"probe": {"glb": str(probe), "usdz": str(usdz)}}, "instances": [instance],
    })
    assert report["point_cells"] == 1 and report["cells"] == 1
    baked, _ = client.tool("blinder_build_cell_hlod", {
        "world_dir": str(world), "key": cell_key(world, "points"), "output_dir": str(root / "mirror-hlod"),
    })
    check_manifest(baked, root / "mirror-hlod")
    assert baked["comparison"]["source"]["draws"] == 2
    assert baked["comparison"]["output"]["draws"] == 2
    assert baked["comparison"]["source"]["triangles"] == baked["comparison"]["output"]["triangles"] == 2
    got = triangles_of(*glb_parts(root / "mirror-hlod/hlod.glb"))
    assert len(got) == 2
    red = next(item for item in got if item[3] == [1, 0, 0, 1])
    blue = next(item for item in got if item[3] == [0, 0, 1, 1])
    # Red has node scale (-2,1,1). Both receive yaw 90 and uniform scale 2.
    assert same_triangle(red[0], [(10, 0, 0), (10, 2, 0), (10, 0, 4)])
    assert not same_triangle(red[0], [(10, 0, 0), (10, 0, 4), (10, 2, 0)])
    assert all(math.dist(n, (0, 2 / math.sqrt(5), 1 / math.sqrt(5))) < 1e-5 for n in red[1])
    assert same_triangle(blue[0], [(12, 0, 0), (12, 2, 0), (14, 0, 0)])
    assert all(math.dist(n, (1, 0, 0)) < 1e-5 for n in blue[1])
    assert "no texture coordinates" in baked["limitations"]
    return [{"position": [10, 0, 0], "color": [1, 0, 0]}, {"position": [12, 0, 0], "color": [0, 0, 1]}]


def check_arch(client, root):
    client.tool("blinder_compile_scene", {"clear": True, "spec": {
        "schema_version": "1.0", "name": "Arch", "units": "meters",
        "materials": {
            "Stone": {"pbr": {"base_color": [.4, .3, .2, 1], "metallic": 0, "roughness": .6}},
            "Clay": {"pbr": {"base_color": [.2, .45, .8, 1], "metallic": 0, "roughness": .6}},
        },
        "objects": [
            {"kind": "cube", "name": "Stone", "location": [0, 0, .5], "scale": [1, .5, .25],
             "rotation": [0, 0, .4], "material": "Stone", "params": {"size": 1}},
            {"kind": "cube", "name": "Clay", "location": [1.2, 0, .4], "scale": [.3, .8, .3],
             "material": "Clay", "params": {"size": 1}},
        ],
    }})
    for profile in ("gltf_game", "usd_arkit"):
        client.tool("blinder_publish_asset", {"profile": profile, "output_dir": str(root / profile)})
    glb, usdz = root / "gltf_game/asset.glb", root / "usd_arkit/asset.usdz"
    instances = [
        {"id": "near", "prototype": "arch", "position": [0, 0, 0], "yaw_degrees": 0, "scale": 1},
        {"id": "far", "prototype": "arch", "position": [4, 1, 2], "yaw_degrees": 90, "scale": 1.5},
    ]
    world = root / "points"
    report, _ = client.tool("blinder_compile_world", {
        "output_dir": str(world), "point_instancing": True, "cell_size": 32,
        "prototypes": {"arch": {"glb": str(glb), "usdz": str(usdz)}}, "instances": instances,
    })
    assert report["point_cells"] == 1 and report["cells"] == 1, report
    key = cell_key(world, "points")
    baked, _ = client.tool("blinder_build_cell_hlod", {
        "world_dir": str(world), "key": key, "output_dir": str(root / "hlod"),
    })
    check_manifest(baked, root / "hlod")
    assert baked["cell"] == key
    assert baked["prototypes"]["arch"] == hashlib.sha256(next(world.glob("*.glb")).read_bytes()).hexdigest()
    assert baked["comparison"]["output"]["draws"] == 1, baked["comparison"]
    assert baked["comparison"]["source"]["draws"] == 4, baked["comparison"]
    assert baked["comparison"]["output"]["triangles"] == baked["comparison"]["source"]["triangles"]
    assert baked["comparison"]["output"]["resident_bytes"] == 0
    assert [item["id"] for item in baked["placements"]] == ["far", "near"]
    doc, blob = glb_parts(root / "hlod/hlod.glb")
    assert len(doc["meshes"][0]["primitives"]) == 1 and "COLOR_0" in doc["meshes"][0]["primitives"][0]["attributes"]
    primitive = doc["meshes"][0]["primitives"][0]
    # Four boxes × six faces × four corners: never weld across hard normals.
    assert doc["accessors"][primitive["attributes"]["POSITION"]]["count"] == baked["counts"]["vertices"] == 96
    indices = doc["accessors"][primitive["indices"]]
    assert indices["count"] == 144 and indices["componentType"] == 5123
    measured, _ = client.tool("blinder_analyze_realtime", {"filepath": str(root / "hlod/hlod.glb")})
    assert measured["geometry"]["draws"] == 1
    assert measured["geometry"]["triangles"] == baked["counts"]["triangles"]
    samples = []
    points, _, colors, _ = triangles_of(doc, blob)[0]
    for instance in instances:
        placement = next(item for item in baked["placements"] if item["id"] == instance["id"])
        # Check all corners of both boxes from authored dimensions, independent
        # of the implementation's transform and glTF node traversal.
        for cx, cz, size, angle, color in (
            (0, .5, (1, .5, .25), .4, [.4, .3, .2]),
            (1.2, .4, (.3, .8, .3), 0, [.2, .45, .8]),
        ):
            for corner in range(8):
                x, y, z = (v * (.5 if corner & (1 << i) else -.5) for i, v in enumerate(size))
                u = cx + x * math.cos(angle) - y * math.sin(angle)
                v = x * math.sin(angle) + y * math.cos(angle)
                # Convert Z-up to Y-up, then apply the far instance's 90° yaw.
                local = (u, cz + z, -v) if instance["id"] == "near" else (-v, cz + z, -u)
                point = [o + instance["scale"] * t for o, t in zip(instance["position"], local)]
                hit = min(range(len(points)), key=lambda i: math.dist(points[i], point))
                assert math.dist(points[hit], point) < 1e-4, (point, points[hit])
                assert math.dist(colors[hit][:3], color) < 1e-4, (color, colors[hit])
                assert any(s["start"] <= hit // 3 < s["start"] + s["count"] for s in placement["triangles"])
                samples.append({"position": point, "color": color})
    compressed = root / "arch.draco.glb"
    client.tool("blinder_export_asset", {"filepath": str(compressed), "profile": "gltf_draco", "qa_enabled": False})
    draco_world = root / "compressed"
    client.tool("blinder_compile_world", {
        "output_dir": str(draco_world), "point_instancing": True, "cell_size": 32,
        "prototypes": {"arch": {"glb": str(compressed), "usdz": str(usdz)}}, "instances": instances,
    })
    compressed_bake, _ = client.tool("blinder_build_cell_hlod", {
        "world_dir": str(draco_world), "key": cell_key(draco_world, "points"),
        "output_dir": str(root / "compressed-hlod"),
    })
    assert compressed_bake["comparison"]["output"]["draws"] == 1
    assert compressed_bake["counts"]["triangles"] == 48
    packed, _, paint, _ = triangles_of(*glb_parts(root / "compressed-hlod/hlod.glb"))[0]
    for sample in samples:
        hit = min(range(len(packed)), key=lambda i: math.dist(packed[i], sample["position"]))
        assert math.dist(packed[hit], sample["position"]) < 1e-4
        assert math.dist(paint[hit][:3], sample["color"]) < 1e-4
    plain = root / "references"
    client.tool("blinder_compile_world", {
        "output_dir": str(plain), "cell_size": 32,
        "prototypes": {"arch": {"glb": str(glb), "usdz": str(usdz)}}, "instances": instances,
    })
    plain_key = cell_key(plain, "references")
    assert "point" in reject(client, plain, {"world_dir": str(plain), "key": plain_key, "output_dir": str(root / "nope")})
    assert not (root / "nope").exists()
    assert "Unknown" in reject(client, world, {"world_dir": str(world), "key": "0" * 64, "output_dir": str(root / "missing")})
    copied = root / "stale"
    shutil.copytree(world, copied)
    payload = next(copied.glob("*.glb"))
    data = bytearray(payload.read_bytes())
    data[-1] ^= 0xFF
    payload.write_bytes(data)
    assert "stale" in reject(client, copied, {"world_dir": str(copied), "key": key, "output_dir": str(root / "stale-out")})
    assert not (root / "stale-out").exists()
    assert "new output directory" in reject(client, world, {"world_dir": str(world), "key": key, "output_dir": str(root / "hlod")})
    textured = root / "textured.glb"
    textured.write_bytes(pack_probe())
    document, binary = glb_parts(textured)
    document["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0}
    textured.write_bytes(repack(document, binary))
    painted = root / "painted"
    client.tool("blinder_compile_world", {
        "output_dir": str(painted), "point_instancing": True, "cell_size": 32,
        "prototypes": {"probe": {"glb": str(textured), "usdz": str(usdz)}},
        "instances": [{"id": "paint", "prototype": "probe", "position": [0, 0, 0]}],
    })
    message = reject(client, painted, {"world_dir": str(painted), "key": cell_key(painted, "points"),
                                       "output_dir": str(root / "painted-out")})
    assert "baseColorTexture" in message and not (root / "painted-out").exists()
    animated = root / "animated.glb"
    animated.write_bytes(pack_probe())
    document, binary = glb_parts(animated)
    document["animations"] = [{"name": "idle", "channels": [], "samplers": []}]
    animated.write_bytes(repack(document, binary))
    loose = root / "unbounded"
    client.tool("blinder_compile_world", {
        "output_dir": str(loose), "point_instancing": True, "cell_size": 32,
        "prototypes": {"probe": {"glb": str(animated), "usdz": str(usdz)}},
        "instances": [{"id": "loose", "prototype": "probe", "position": [0, 0, 0]}],
    })
    assert "Unbounded" in reject(client, loose, {
        "world_dir": str(loose), "key": json.loads((loose / "world.json").read_text())["cells"][0]["key"],
        "output_dir": str(root / "loose-out")})
    assert not (root / "loose-out").exists()
    colliders = root / "colliders"
    shutil.copytree(world, colliders)
    manifest = json.loads((colliders / "world.json").read_text())
    entry = manifest["cells"][0]
    payload = json.loads((colliders / entry["runtime"]).read_text())
    payload["prototypes"]["arch"]["collision_boxes"] = [{"id": "box", "center": [0, 0, 0], "size": [1, 1, 1]}]
    data = canonical(payload)
    bumped = hashlib.sha256(data).hexdigest()
    (colliders / entry["runtime"]).unlink()
    (colliders / entry["usd"]).rename(colliders / f"{bumped}.usda")
    (colliders / f"{bumped}.json").write_bytes(data)
    entry.update(key=bumped, runtime=f"{bumped}.json", usd=f"{bumped}.usda")
    (colliders / "world.json").write_bytes(canonical(manifest))
    assert "Source tangents were omitted" in baked["limitations"], baked["limitations"]
    assert "collision" in reject(client, colliders, {
        "world_dir": str(colliders), "key": bumped, "output_dir": str(root / "collider-out")})
    assert not (root / "collider-out").exists()
    return samples


def check_godot(godot, root):
    here = Path(__file__).resolve().parent
    world = root / "points"
    project = root / "project"
    project.mkdir()
    (project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CellBake"\n')
    result = subprocess.run([
        godot, "--path", project, "--rendering-method", "gl_compatibility",
        "--audio-driver", "Dummy", "--quit-after", "180", "--script", here / "consumers/world_hlod.gd",
        "--", here.parents[1] / "scripts/blinder_agent_kit/blinder_cell.gd",
        world, cell_key(world, "points"), root / "hlod",
    ], text=True, capture_output=True, timeout=120)
    output = result.stdout + result.stderr
    if result.returncode or "PASS: arch bake" not in result.stdout or "ERROR:" in output or "HLOD FAIL" in output:
        raise AssertionError(output)
    print(result.stdout)
    source = next(world.glob("*.glb"))
    print("GLB bytes: shared prototype", source.stat().st_size, "bake", (root / "hlod/hlod.glb").stat().st_size)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--godot", help="Compare rendered source and baked cells (requires a display)")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        client = session(args.binary)
        try:
            names = {tool["name"] for tool in client.call("tools/list")["result"]["tools"]}
            assert "blinder_build_cell_hlod" in names
            samples = check_arch(client, root)
            probe_samples = check_probe(client, root, root / "usd_arkit/asset.usdz")
        finally:
            client.close()
        if args.consumers:
            reader = Path(__file__).resolve().parent / "consumers" / "world_hlod.mjs"
            for name, draws, rows in (("hlod", 1, samples), ("mirror-hlod", 2, probe_samples)):
                expect = root / "expect.json"
                expect.write_text(json.dumps({"draws": draws, "samples": rows}))
                subprocess.run(["node", str(reader), str(root / name / "hlod.glb"), str(expect)], check=True)
        if args.godot:
            check_godot(args.godot, root)
    print("world hlod ok")


if __name__ == "__main__":
    main()
