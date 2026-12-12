#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bake a trusted point cell and check positions, normals, colors, and draws."""

import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

import numpy as np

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
    dtype = {5123: "<u2", 5125: "<u4", 5126: "<f4"}[acc["componentType"]]
    width = np.dtype(dtype).itemsize
    stride = view.get("byteStride", width * kind)
    base = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    raw = np.ndarray((acc["count"], kind), dtype, blob, base, (stride, width))
    return np.array(raw, dtype=np.float64)


def node_matrix(node):
    if "matrix" in node:
        return np.asarray(node["matrix"], dtype=np.float64).reshape(4, 4).T
    rot = node.get("rotation", (0, 0, 0, 1))
    x, y, z, w = rot
    matrix = np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y), 0],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x), 0],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y), 0],
        [0, 0, 0, 1],
    ], dtype=np.float64)
    matrix[:3, :3] *= node.get("scale", (1, 1, 1))
    matrix[:3, 3] = node.get("translation", (0, 0, 0))
    return matrix


def corners(doc, blob):
    """Prototype-space triangles after node transforms, inverse-transpose normals, and winding."""
    nodes, meshes = doc["nodes"], doc["meshes"]
    found = []

    def walk(index, parent):
        node = nodes[index]
        matrix = parent @ node_matrix(node)
        if "mesh" in node:
            linear = matrix[:3, :3]
            normal = np.linalg.inv(linear).T
            flip = np.linalg.det(linear) < 0
            for primitive in meshes[node["mesh"]]["primitives"]:
                attrs = primitive["attributes"]
                points = values(doc, blob, attrs["POSITION"])
                norms = values(doc, blob, attrs["NORMAL"])
                idx = values(doc, blob, primitive["indices"]).astype(np.int64).reshape(-1, 3)
                pos = points[idx] @ linear.T + matrix[:3, 3]
                nrm = norms[idx] @ normal.T
                nrm /= np.linalg.norm(nrm, axis=2, keepdims=True)
                if flip:
                    pos, nrm = pos[:, [0, 2, 1]], nrm[:, [0, 2, 1]]
                material = doc["materials"][primitive["material"]]
                color = material["pbrMetallicRoughness"].get("baseColorFactor", [1, 1, 1, 1])
                found.append((pos, nrm, np.asarray(color, dtype=np.float64), material))
        for child in node.get("children", []):
            walk(child, matrix)

    for root in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        walk(root, np.eye(4))
    return found


def place(points, instance):
    yaw = math.radians(instance.get("yaw_degrees", 0))
    scale = instance.get("scale", 1)
    cosine, sine = math.cos(yaw), math.sin(yaw)
    x, y, z = (points * scale).transpose(2, 0, 1)
    return np.stack([
        cosine * x + sine * z + instance["position"][0],
        y + instance["position"][1],
        -sine * x + cosine * z + instance["position"][2],
    ], axis=-1)


def rotate_normal(normals, instance):
    yaw = math.radians(instance.get("yaw_degrees", 0))
    cosine, sine = math.cos(yaw), math.sin(yaw)
    rotation = np.array([[cosine, 0, sine], [0, 1, 0], [-sine, 0, cosine]], dtype=np.float64)
    transformed = normals @ rotation.T
    return transformed / np.linalg.norm(transformed, axis=2, keepdims=True)


def pack_probe():
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [0, 1, 1], [0, 0, 2]], "<f4")
    normals = np.array([[1, 1, 0], [1, 1, 0], [1, 1, 0], [0, 0, 1], [0, 0, 1], [0, 0, 1]], "<f4")
    normals /= np.linalg.norm(normals, axis=1, keepdims=True)
    indices = np.array([0, 1, 2, 0, 1, 2], dtype="<u2")
    blob = bytearray(positions.tobytes() + normals.tobytes() + indices.tobytes())
    views = [
        {"buffer": 0, "byteOffset": 0, "byteLength": positions.nbytes, "target": 34962},
        {"buffer": 0, "byteOffset": positions.nbytes, "byteLength": normals.nbytes, "target": 34962},
        {"buffer": 0, "byteOffset": positions.nbytes + normals.nbytes, "byteLength": indices.nbytes, "target": 34963},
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
    text = json.dumps(doc, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    blob.extend(b"\0" * (-len(blob) % 4))
    body = struct.pack("<I4s", len(text), b"JSON") + text + struct.pack("<I4s", len(blob), b"BIN\0") + blob
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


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
        idx = values(doc, blob, primitive["indices"]).astype(np.int64).reshape(-1, 3)
        color = values(doc, blob, attrs["COLOR_0"])[idx] if "COLOR_0" in attrs else None
        factor = doc["materials"][primitive["material"]]["pbrMetallicRoughness"]["baseColorFactor"]
        out.append((points[idx], norms[idx], color, np.asarray(factor, dtype=np.float64)))
    return out


def same_triangle(got, expected):
    return any(np.allclose(np.roll(got, shift, axis=0), expected, atol=1e-5) for shift in range(3))


def check_manifest(report, world):
    written = json.loads((world / "hlod.json").read_text())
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
    doc, blob = glb_parts(probe)
    expected = []
    for pos, nrm, color, _material in corners(doc, blob):
        expected.append((place(pos, instance)[0], rotate_normal(nrm, instance)[0], color))
    got = triangles_of(*glb_parts(root / "mirror-hlod/hlod.glb"))
    assert len(got) == 2
    for pos, nrm, color in expected:
        match = next(item for item in got if np.allclose(item[3][:3], color[:3], atol=1e-5))
        assert same_triangle(match[0][0], pos)
        assert np.allclose(match[1][0], nrm[0], atol=1e-5)
    # The mirrored diagonal normal is not the forward-scaled normal.
    forward = np.array([-2, 1, 0], dtype=np.float64)
    forward /= np.linalg.norm(forward)
    yaw = np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]], dtype=np.float64)
    forward = yaw @ forward
    red = next(item for item in got if item[3][0] > 0.5)
    assert not np.allclose(red[1][0], forward, atol=1e-3)
    # Node scale (-2, 1, 1) then yaw 90 and uniform scale 2. Inverse transpose, then the flip.
    assert same_triangle(red[0][0], np.array([[10, 0, 0], [10, 2, 0], [10, 0, 4]], dtype=np.float64))
    assert not same_triangle(red[0][0], np.array([[10, 0, 0], [10, 0, 4], [10, 2, 0]], dtype=np.float64))
    assert np.allclose(red[1][0], np.array([0, 2, 1], dtype=np.float64) / math.sqrt(5), atol=1e-5)
    blue = next(item for item in got if item[3][2] > 0.5)
    assert "no texture coordinates" in baked["limitations"]
    return [{"position": red[0][0][0].tolist(), "color": [1, 0, 0]},
            {"position": blue[0][0][0].tolist(), "color": [0, 0, 1]}]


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
    assert baked["comparison"]["source"]["draws"] > 1, baked["comparison"]
    assert baked["comparison"]["output"]["triangles"] == baked["comparison"]["source"]["triangles"]
    assert baked["comparison"]["output"]["resident_bytes"] == 0
    assert [item["id"] for item in baked["placements"]] == ["far", "near"]
    doc, blob = glb_parts(root / "hlod/hlod.glb")
    assert len(doc["meshes"][0]["primitives"]) == 1 and "COLOR_0" in doc["meshes"][0]["primitives"][0]["attributes"]
    measured, _ = client.tool("blinder_analyze_realtime", {"filepath": str(root / "hlod/hlod.glb")})
    assert measured["geometry"]["draws"] == 1
    assert measured["geometry"]["triangles"] == baked["counts"]["triangles"]
    source = corners(*glb_parts(glb))
    assert len({tuple(np.round(item[2], 5)) for item in source}) == 2
    samples = []
    hlod = triangles_of(doc, blob)[0]
    for instance in instances:
        pos, _nrm, color, _material = source[0]
        world_pos = place(pos[:1], instance)[0, 0]
        flat = hlod[0].reshape(-1, 3)
        hit = np.linalg.norm(flat - world_pos, axis=1).argmin()
        assert np.allclose(flat[hit], world_pos, atol=1e-4)
        assert np.allclose(hlod[2].reshape(-1, 4)[hit][:3], color[:3], atol=1e-4)
        samples.append({"position": world_pos.tolist(), "color": color[:3].tolist()})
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


def main():
    binary = sys.argv[1]
    consumers = "--consumers" in sys.argv[2:]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        client = session(binary)
        try:
            names = {tool["name"] for tool in client.call("tools/list")["result"]["tools"]}
            assert "blinder_build_cell_hlod" in names
            samples = check_arch(client, root)
            probe_samples = check_probe(client, root, root / "usd_arkit/asset.usdz")
        finally:
            client.close()
        if consumers:
            link = Path(__file__).resolve().parent / "consumers" / "node_modules"
            target = Path("/agent/repos/blinder/tests/blinder/consumers/node_modules")
            created = False
            if not link.exists():
                link.symlink_to(target, target_is_directory=True)
                created = True
            try:
                expect = root / "expect.json"
                expect.write_text(json.dumps({"draws": 1, "samples": samples}))
                subprocess.run(["node", str(link.parent / "world_hlod.mjs"), str(root / "hlod/hlod.glb"), str(expect)], check=True)
                expect.write_text(json.dumps({"draws": 2, "samples": probe_samples}))
                subprocess.run(["node", str(link.parent / "world_hlod.mjs"), str(root / "mirror-hlod/hlod.glb"), str(expect)], check=True)
            finally:
                if created:
                    link.unlink()
    print("world hlod ok")


if __name__ == "__main__":
    main()
