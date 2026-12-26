#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""KHR_mesh_quantization for signed normalized BYTE and SHORT.

BYTE positions and normals include stored -128, which decodes
to -1 rather than -128/127. SHORT positions and normals include -32768. Both
nodes translate and scale nonuniformly, with no rotation. UVs are normalized
unsigned bytes and shorts. The BYTE mesh applies node weight 0.5 over a mesh
default of 0. World position is translation + scale * (base + weight * delta).
Import is that point after Y-up to Z-up.

    python3 tests/blinder/gltf_quantization_test.py /path/to/blinder --consumers
"""

import argparse
import json
import math
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

from agent_e2e_test import McpClient
from gltf_core_test import glb

BYTE_LIMIT = 127
SHORT_LIMIT = 32767
WEIGHT = 0.5
TOLERANCE_M = 1e-5
# Import writes normals into the 16-bit corner-fan attribute. One angular step
# on a unit vector is about 1e-4; the decoded axis and sign stay exact.
CORNER_FAN = 2.5e-4

BYTE_POSITION = ((-128, 64, -32), (127, -96, 16), (-64, 127, 96))
BYTE_NORMAL = ((0, 127, 0), (-128, 0, 0), (0, 0, 127))
BYTE_UV = ((0, 0), (255, 128), (64, 255))
BYTE_DELTA = ((20, -10, 5), (-15, 8, -4), (6, 12, -20))
SHORT_POSITION = ((-32768, 10000, -20000), (32767, -25000, 5000), (15000, 32767, -32767))
SHORT_NORMAL = ((32767, 0, 0), (0, -32768, 0), (0, 0, 32767))
SHORT_UV = ((0, 65535), (32768, 0), (65535, 32767))

BYTE_NODE = {"translation": (1.25, -0.5, 2.0), "scale": (2.0, 0.5, 1.5)}
SHORT_NODE = {"translation": (-3.0, 1.75, -0.25), "scale": (0.25, 3.0, 2.0)}


def signed(value, limit):
    return max(value / limit, -1.0)


def rows(values, decode):
    return [tuple(decode(component) for component in row) for row in values]


def bounds(decoded):
    return (
        [min(row[axis] for row in decoded) for axis in range(len(decoded[0]))],
        [max(row[axis] for row in decoded) for axis in range(len(decoded[0]))],
    )


def finite_rows(values):
    assert len(values) > 0
    width = len(values[0])
    assert width > 0 and all(
        len(row) == width and all(math.isfinite(item) for item in row) for row in values)
    return width


def peak(found, expected):
    assert len(found) == len(expected) > 0
    assert finite_rows(found) == finite_rows(expected)
    return max(math.dist(got, want) for got, want in zip(found, expected))


def span(found, expected):
    assert len(found) == len(expected) > 0
    assert all(math.isfinite(item) for item in (*found, *expected))
    return math.dist(found, expected)


BYTE_LOCAL = rows(BYTE_POSITION, lambda value: signed(value, BYTE_LIMIT))
BYTE_NORMALS = rows(BYTE_NORMAL, lambda value: signed(value, BYTE_LIMIT))
BYTE_UVS = rows(BYTE_UV, lambda value: value / 255)
BYTE_DELTAS = rows(BYTE_DELTA, lambda value: signed(value, BYTE_LIMIT))
SHORT_LOCAL = rows(SHORT_POSITION, lambda value: signed(value, SHORT_LIMIT))
SHORT_NORMALS = rows(SHORT_NORMAL, lambda value: signed(value, SHORT_LIMIT))
SHORT_UVS = rows(SHORT_UV, lambda value: value / 65535)


def morphed(local, delta):
    return tuple(base + WEIGHT * offset for base, offset in zip(local, delta))


def placed(node, local):
    translation, scale = node["translation"], node["scale"]
    return [translation[axis] + scale[axis] * local[axis] for axis in range(3)]


def zup(point):
    return [point[0], -point[2], point[1]]


def zscale(scale):
    return [scale[0], scale[2], scale[1]]


def flip_v(uv):
    return [uv[0], 1.0 - uv[1]]


BYTE_WORLD = [placed(BYTE_NODE, morphed(local, delta)) for local, delta in zip(BYTE_LOCAL, BYTE_DELTAS)]
SHORT_WORLD = [placed(SHORT_NODE, local) for local in SHORT_LOCAL]
_PACK = {5120: "b", 5121: "B", 5122: "h", 5123: "H"}


def fixture():
    assert math.dist(BYTE_WORLD[0], placed(BYTE_NODE, BYTE_LOCAL[0])) > 1e-3
    data, views, accessors = bytearray(), [], []

    def add(raw, code, target=34962):
        width = len(raw[0])
        fmt = struct.Struct("<" + _PACK[code] * width)
        # Attributes, including morph deltas, start each element on 4 bytes.
        # BYTE uses stride 4 and SHORT VEC3 uses 8.
        stride = (fmt.size + 3) & ~3 if target == 34962 else fmt.size
        payload = b"".join(fmt.pack(*row).ljust(stride, b"\0") for row in raw)
        data.extend(bytes(-len(data) % 4))
        view = {"buffer": 0, "byteOffset": len(data), "byteLength": len(payload), "target": target}
        if stride != fmt.size:
            view["byteStride"] = stride
        views.append(view)
        data.extend(payload)
        lo, hi = bounds(raw)
        accessors.append({
            "bufferView": len(views) - 1, "componentType": code, "count": len(raw),
            "type": "SCALAR" if width == 1 else f"VEC{width}", "min": lo, "max": hi, "normalized": target == 34962,
        })
        return len(accessors) - 1

    byte_position = add(BYTE_POSITION, 5120)
    byte_normal = add(BYTE_NORMAL, 5120)
    byte_uv = add(BYTE_UV, 5121)
    byte_delta = add(BYTE_DELTA, 5120)
    short_position = add(SHORT_POSITION, 5122)
    short_normal = add(SHORT_NORMAL, 5122)
    short_uv = add(SHORT_UV, 5123)
    indices = add(((0,), (1,), (2,)), 5123, 34963)
    doc = {
        "asset": {"version": "2.0"},
        "extensionsUsed": ["KHR_mesh_quantization"],
        "extensionsRequired": ["KHR_mesh_quantization"],
        "scene": 0,
        "scenes": [{"nodes": [0, 1]}],
        "nodes": [
            {"name": "Byte", "mesh": 0, "weights": [WEIGHT], **BYTE_NODE},
            {"name": "Short", "mesh": 1, **SHORT_NODE},
        ],
        "meshes": [
            {"name": "Byte", "weights": [0], "extras": {"targetNames": ["Shift"]}, "primitives": [{
                "attributes": {"POSITION": byte_position, "NORMAL": byte_normal, "TEXCOORD_0": byte_uv},
                "targets": [{"POSITION": byte_delta}],
                "indices": indices,
            }]},
            {"name": "Short", "primitives": [{
                "attributes": {"POSITION": short_position, "NORMAL": short_normal, "TEXCOORD_0": short_uv},
                "indices": indices,
            }]},
        ],
        "buffers": [{"byteLength": len(data)}],
        "bufferViews": views,
        "accessors": accessors,
    }
    assert [views[index].get("byteStride") for index in (byte_position, byte_normal, byte_uv, byte_delta)] == [4] * 4
    assert [views[index].get("byteStride") for index in (short_position, short_normal)] == [8, 8]
    assert "byteStride" not in views[short_uv] and "byteStride" not in views[indices]
    return glb(doc, bytes(data)), {
        "byte_position": byte_position, "byte_normal": byte_normal,
        "short_position": short_position, "short_normal": short_normal,
    }


def check_accessors(client, path, indices):
    def read(index, **extra):
        values = client.tool("blinder_read_gltf_accessor", {"filepath": str(path), "index": index, **extra})[0]["values"]
        finite_rows(values)
        return values

    stored = (
        ("byte_position", 0, 0, -128),
        ("short_position", 0, 0, -32768),
        ("byte_normal", 1, 0, -128),
        ("short_normal", 1, 1, -32768),
    )
    for name, row, column, expect in stored:
        values = read(indices[name], raw=True)
        assert len(values) == 3 and values[row][column] == expect
    decoded = (
        ("byte_position", BYTE_LOCAL), ("byte_normal", BYTE_NORMALS),
        ("short_position", SHORT_LOCAL), ("short_normal", SHORT_NORMALS),
    )
    gaps = tuple(peak(read(indices[name]), want) for name, want in decoded)
    assert all(math.isfinite(gap) for gap in gaps) and max(gaps) < 1e-12, gaps
    print("accessor decode peak", f"{max(gaps):.9e}")


def check_sample(client, path):
    def gap(node, expected):
        result = client.tool("blinder_sample_gltf_vertices", {
            "filepath": str(path), "node": node, "vertices": [0, 1, 2], "seconds": [0.0],
        })[0]
        assert result["space"] == "gltf_world" and result["up_axis"] == "Y" and result["unit"] == "m"
        assert len(result["positions"]) == 1
        return peak(result["positions"][0], expected)

    gaps = (gap(0, BYTE_WORLD), gap(1, SHORT_WORLD))
    assert all(math.isfinite(item) for item in gaps) and max(gaps) < TOLERANCE_M, gaps
    print("sample_gltf_vertices peak", f"{max(gaps):.9e}", "m")


IMPORT = r"""
graph = blinder.context.evaluated_depsgraph_get()
result = {}
for name in ("Byte", "Short"):
    base = blinder.data.objects[name]
    evaluated = base.evaluated_get(graph)
    layer = base.data.uv_layers.active.data
    keys = base.data.shape_keys
    entry = {
        "location": list(base.location),
        "scale": list(base.scale),
        "rotation": list(base.rotation_euler),
        "basis": [list(vertex.co) for vertex in base.data.vertices],
        "world": [list(evaluated.matrix_world @ vertex.co) for vertex in evaluated.data.vertices],
        "loops": [{
            "vertex": loop.vertex_index,
            "normal": list(loop.normal),
            "uv": list(layer[loop.index].uv),
        } for loop in base.data.loops],
    }
    if keys:
        entry["weight"] = keys.key_blocks["Shift"].value
        entry["delta"] = [
            list(keys.key_blocks["Shift"].data[i].co - keys.key_blocks["Basis"].data[i].co)
            for i in range(len(base.data.vertices))
        ]
    result[name] = entry
"""


def by_vertex(loops):
    ordered = sorted(loops, key=lambda loop: loop["vertex"])
    assert [loop["vertex"] for loop in ordered] == [0, 1, 2], ordered
    return ordered


def check_import(client, path):
    report = client.tool("blinder_import_asset", {"filepath": str(path)})[0]
    assert not report["reports"], report
    payload = client.tool("blinder_run_python", {"code": IMPORT})[0]
    assert payload["ok"], payload
    byte, short = payload["result"]["Byte"], payload["result"]["Short"]
    assert "weight" not in short and short.get("delta") is None
    assert math.isfinite(byte["weight"]) and len(byte["delta"]) == 3
    assert byte["weight"] == WEIGHT
    assert peak(byte["delta"], [zup(delta) for delta in BYTE_DELTAS]) < TOLERANCE_M
    for obj, node, local, world, normals, uvs in (
        (byte, BYTE_NODE, BYTE_LOCAL, BYTE_WORLD, BYTE_NORMALS, BYTE_UVS),
        (short, SHORT_NODE, SHORT_LOCAL, SHORT_WORLD, SHORT_NORMALS, SHORT_UVS),
    ):
        loops = by_vertex(obj["loops"])
        assert span(obj["scale"], zscale(node["scale"])) < 1e-6
        assert span(obj["rotation"], (0, 0, 0)) < 1e-6
        assert span(obj["location"], zup(node["translation"])) < TOLERANCE_M
        assert peak(obj["basis"], [zup(v) for v in local]) < TOLERANCE_M
        assert peak([loop["uv"] for loop in loops], [flip_v(uv) for uv in uvs]) < 1e-6
        position = peak(obj["world"], [zup(v) for v in world])
        normal = peak([loop["normal"] for loop in loops], [zup(v) for v in normals])
        print(f"scene import world peak {position:.9e} m, normal {normal:.9e}")
        assert position < TOLERANCE_M and normal < CORNER_FAN


def _png_bytes() -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"\x00" + bytes((40, 120, 200))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def _unpack_glb(data: bytes):
    size, = struct.unpack_from("<I", data, 12)
    document = json.loads(data[20:20 + size])
    binary = data[20 + size:]
    if binary:
        blob_size, tag = struct.unpack_from("<I4s", binary, 0)
        assert tag == b"BIN\0", tag
        binary = binary[8:8 + blob_size]
    return document, binary


def _quantize(client, source: Path, output: Path):
    written = client.tool("blinder_run_python", {"code":
        "from blinder.gltf_quantize import quantize_mesh\n"
        f"result = quantize_mesh({str(source)!r}, {str(output)!r})\n"
    })[0]
    assert output.is_file(), written
    return written


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    args = parser.parse_args()
    blob, indices = fixture()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "quantized.glb"
        path.write_bytes(blob)
        client = McpClient(args.binary)
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            check_accessors(client, path, indices)
            check_sample(client, path)
            check_import(client, path)
            source = Path(tmp) / "plain.glb"
            from gltf_core_test import glb as pack
            positions = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
            indices_bytes = struct.pack("<3H", 0, 1, 2)
            blob = positions + b"\x00\x00" + indices_bytes
            source.write_bytes(pack({
                "asset": {"version": "2.0"},
                "buffers": [{"byteLength": len(blob)}],
                "bufferViews": [
                    {"buffer": 0, "byteOffset": 0, "byteLength": 36},
                    {"buffer": 0, "byteOffset": 38, "byteLength": 6},
                ],
                "accessors": [
                    {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
                    {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"},
                ],
                "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
                "nodes": [{"mesh": 0}],
                "scenes": [{"nodes": [0]}],
                "scene": 0,
            }, blob))
            quantized = Path(tmp) / "written.glb"
            _quantize(client, source, quantized)
            inspected = client.tool("blinder_inspect_gltf", {"filepath": str(quantized)})[0]
            assert "KHR_mesh_quantization" in inspected["extensions_required"], inspected
            sampled = client.tool("blinder_sample_gltf_vertices", {
                "filepath": str(quantized), "node": 0, "vertices": [0, 1, 2], "seconds": [0.0],
            })[0]
            decoded_gap = peak(sampled["positions"][0], [(0, 0, 0), (1, 0, 0), (0, 1, 0)])
            assert decoded_gap < 1e-4, (decoded_gap, sampled)

            png = _png_bytes()
            textured = Path(tmp) / "textured.glb"
            positions = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 1)
            times = struct.pack("<2f", 0.0, 1.0)
            translations = struct.pack("<6f", 0, 0, 0, 0, 0.25, 0)
            inverse_bind = struct.pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
            joints = struct.pack("<12H", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
            weights = struct.pack("<12f", 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0)
            morph = struct.pack("<9f", 0, 0, 0.2, 0, 0, 0.2, 0, 0, 0.2)
            chunks = [
                positions, indices_bytes, png, times, translations, inverse_bind, joints, weights, morph,
            ]
            views = []
            payload = b""
            for chunk in chunks:
                payload += b"\x00" * ((4 - (len(payload) % 4)) % 4)
                views.append({"buffer": 0, "byteOffset": len(payload), "byteLength": len(chunk)})
                payload += chunk
            textured.write_bytes(pack({
                "asset": {"version": "2.0"},
                "buffers": [{"byteLength": len(payload)}],
                "bufferViews": views,
                "accessors": [
                    {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
                    {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"},
                    {"bufferView": 3, "componentType": 5126, "count": 2, "type": "SCALAR"},
                    {"bufferView": 4, "componentType": 5126, "count": 2, "type": "VEC3"},
                    {"bufferView": 5, "componentType": 5126, "count": 1, "type": "MAT4"},
                    {"bufferView": 6, "componentType": 5123, "count": 3, "type": "VEC4"},
                    {"bufferView": 7, "componentType": 5126, "count": 3, "type": "VEC4"},
                    {"bufferView": 8, "componentType": 5126, "count": 3, "type": "VEC3"},
                ],
                "images": [{"bufferView": 2, "mimeType": "image/png"}],
                "textures": [{"source": 0}],
                "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
                "meshes": [{"primitives": [{
                    "attributes": {"POSITION": 0, "JOINTS_0": 5, "WEIGHTS_0": 6},
                    "indices": 1,
                    "material": 0,
                    "targets": [{"POSITION": 7}],
                }], "weights": [0.0]}],
                "skins": [{"joints": [1], "inverseBindMatrices": 4}],
                "animations": [{
                    "samplers": [{"input": 2, "output": 3}],
                    "channels": [{"sampler": 0, "target": {"node": 0, "path": "translation"}}],
                }],
                "nodes": [{"mesh": 0, "skin": 0}, {"name": "Bone"}],
                "scenes": [{"nodes": [0, 1]}],
                "scene": 0,
            }, payload))
            textured_out = Path(tmp) / "textured-quantized.glb"
            _quantize(client, textured, textured_out)
            document, binary = _unpack_glb(textured_out.read_bytes())
            image = document["images"][0]
            view = document["bufferViews"][image["bufferView"]]
            start = int(view.get("byteOffset") or 0)
            payload_bytes = binary[start:start + int(view["byteLength"])]
            assert payload_bytes == png, payload_bytes[:16]
            assert document["textures"][0]["source"] == 0
            assert document["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"] == {"index": 0}
            times_read = client.tool("blinder_read_gltf_accessor", {
                "filepath": str(textured_out), "index": 2,
            })[0]["values"]
            assert times_read == [[0.0], [1.0]], times_read
            ibm = client.tool("blinder_read_gltf_accessor", {
                "filepath": str(textured_out), "index": 4, "raw": True,
            })[0]["values"]
            assert ibm[0][0] == 1 and ibm[0][15] == 1, ibm
            morph_values = client.tool("blinder_read_gltf_accessor", {
                "filepath": str(textured_out), "index": 7,
            })[0]["values"]
            # Half-extent on Z is 0.5, so a 0.2 m delta becomes 0.4 in local space.
            assert abs(morph_values[0][2] - 0.4) < 1e-6, morph_values
        finally:
            client.close()
        if args.consumers:
            expected = Path(tmp) / "expected.json"
            expected.write_text(json.dumps({
                "byte": {
                    "name": "Byte", "translation": list(BYTE_NODE["translation"]),
                    "scale": list(BYTE_NODE["scale"]), "weight": WEIGHT,
                    "world": BYTE_WORLD, "normals": BYTE_NORMALS, "uvs": BYTE_UVS,
                },
                "short": {
                    "name": "Short", "translation": list(SHORT_NODE["translation"]),
                    "scale": list(SHORT_NODE["scale"]),
                    "world": SHORT_WORLD, "normals": SHORT_NORMALS, "uvs": SHORT_UVS,
                },
            }))
            subprocess.run(
                ["node", Path(__file__).parent / "consumers/gltf_quantization.mjs", path, expected],
                check=True, timeout=60,
            )
    print("glTF mesh quantization ok")


if __name__ == "__main__":
    main()
