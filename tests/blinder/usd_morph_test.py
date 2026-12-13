#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compile a low-rank textured USD cache to a morph GLB and roll failed writes back."""

import argparse
import hashlib
import json
import math
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

from agent_e2e_test import McpClient
from quadruped_test import accessor_values, read_glb

FPS = 24
NX, NY = 4, 3
DX, DY = 20.0, 16.0
ORIGIN = (10.0, -4.0)
AMP = 0.8
PHASE = 0.7
TIMES = [-1.5 + i * 0.5 for i in range(13)]
MAX_ERROR = 0.0005
MAX_NORMAL = 2.0
GAME = {"game:tag": "wave", "game:lane": 2, "game:gain": 0.25}
TOOL = "blinder_compile_usd_morph"


def f32(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


def usd_point(i, j, time):
    span = TIMES[-1] - TIMES[0]
    theta = 2 * math.pi * i / (NX - 1) + PHASE - 2 * math.pi * (time - TIMES[0]) / span
    return [f32(ORIGIN[0] + i * DX), f32(ORIGIN[1] + j * DY), f32(AMP * math.sin(theta))]


def gltf_point(point):
    x, y, z = point
    return (x * 0.01, z * 0.01, -y * 0.01)


def grid(width, height):
    quads = []
    for j in range(height - 1):
        for i in range(width - 1):
            base = j * width + i
            quads.append((base, base + 1, base + width + 1, base + width))
    # Quads split 012 then 023, with the original corner order kept.
    triangles = [quad[:3] for quad in quads] + [(quad[0], quad[2], quad[3]) for quad in quads]
    return quads, triangles


def points_at(time):
    return [usd_point(i, j, time) for j in range(NY) for i in range(NX)]


def surface_at(time):
    return [gltf_point(point) for point in points_at(time)]


def smooth(points, triangles):
    acc = [[0.0, 0.0, 0.0] for _ in points]
    for i0, i1, i2 in triangles:
        ax, ay, az = (points[i1][k] - points[i0][k] for k in range(3))
        bx, by, bz = (points[i2][k] - points[i0][k] for k in range(3))
        face = (ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx)
        for index in (i0, i1, i2):
            for axis in range(3):
                acc[index][axis] += face[axis]
    normals = []
    for row in acc:
        length = math.sqrt(sum(value * value for value in row))
        assert length > 0, row
        normals.append(tuple(value / length for value in row))
    return normals


def expected_samples(triangles, keys):
    samples = []
    for index, (seconds, positions) in enumerate(keys):
        samples.append({"seconds": seconds, "positions": positions, "normals": smooth(positions, triangles)})
        if index + 1 == len(keys):
            continue
        nxt = keys[index + 1][1]
        mid = [tuple((positions[v][k] + nxt[v][k]) / 2 for k in range(3)) for v in range(len(positions))]
        samples.append({
            "seconds": (seconds + keys[index + 1][0]) / 2,
            "positions": mid,
            "normals": smooth(mid, triangles),
        })
    return samples


def st_values():
    return [[f32(i / (NX - 1)), f32(j / (NY - 1))] for j in range(NY) for i in range(NX)]


def stage_prims(quads):
    mesh = {
        "path": "/Shot/Grid", "type": "Mesh", "subdivision_scheme": "none",
        "points": points_at(TIMES[0]),
        "face_vertex_counts": [4] * len(quads),
        "face_vertex_indices": [index for quad in quads for index in quad],
        "point_samples": [{"time": time, "value": points_at(time)} for time in TIMES],
        "primvars": [{"name": "st", "type": "texCoord2f", "interpolation": "vertex", "values": st_values()}],
        "attributes": [
            {"name": "game:tag", "type": "string", "value": GAME["game:tag"]},
            {"name": "game:lane", "type": "int", "value": GAME["game:lane"]},
            {"name": "game:gain", "type": "float", "value": GAME["game:gain"]},
        ],
    }
    return [{"path": "/Shot", "type": "Xform"}, mesh]


def png_rgb(data):
    assert data[:8] == b"\x89PNG\r\n\x1a\n", data[:8]
    pos, compressed = 8, b""
    width = height = None
    while pos + 12 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        tag, chunk = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, bit, color, _comp, _filt, inter = struct.unpack(">IIBBBBB", chunk)
            assert (bit, color, inter) == (8, 2, 0), (bit, color, inter)
        elif tag == b"IDAT":
            compressed += chunk
        elif tag == b"IEND":
            break
    raw = zlib.decompress(compressed)
    stride = width * 3
    rows = []
    cursor = 0
    for _ in range(height):
        assert raw[cursor] == 0
        cursor += 1
        rows.append(raw[cursor:cursor + stride])
        cursor += stride
    return b"".join(rows)


def view_bytes(doc, blob, index):
    view = doc["bufferViews"][index]
    start = view.get("byteOffset", 0)
    return blob[start:start + view["byteLength"]]


def grouped(values, width):
    return [values[i:i + width] for i in range(0, len(values), width)]


def mix(base, deltas, weights):
    posed = [list(point) for point in base]
    for weight, delta in zip(weights, deltas, strict=True):
        for index, point in enumerate(delta):
            for axis in range(3):
                posed[index][axis] += weight * point[axis]
    return posed


def gap(left, right):
    return math.sqrt(sum((left[axis] - right[axis]) ** 2 for axis in range(3)))


def degrees(raw, unit):
    length = math.sqrt(sum(value * value for value in raw))
    assert length > 0
    cosine = sum(raw[axis] / length * unit[axis] for axis in range(3))
    return math.degrees(math.acos(min(1.0, max(-1.0, cosine))))


def rejected(client, arguments, path, needle):
    before = sorted(item.name for item in path.parent.iterdir())
    resp = client.call("tools/call", {"name": TOOL, "arguments": arguments})
    result = resp.get("result")
    assert result and result.get("isError") and needle in result["content"][0]["text"], resp
    assert not path.exists()
    assert sorted(item.name for item in path.parent.iterdir()) == before


def inspect_glb(path, report, textures, samples, triangles):
    doc, blob = read_glb(path)
    node = doc["nodes"][0]
    assert node["name"] == "Grid" and node["extras"] == GAME
    primitive = doc["meshes"][0]["primitives"][0]
    flat = tuple(index for tri in triangles for index in tri)
    assert accessor_values(doc, blob, primitive["indices"])[0] == flat
    coords = grouped(accessor_values(doc, blob, primitive["attributes"]["TEXCOORD_0"])[0], 2)
    for got, st in zip(coords, st_values(), strict=True):
        assert abs(got[0] - st[0]) < 1e-5 and abs(got[1] - (1 - st[1])) < 1e-5, (got, st)
    assert abs(coords[0][1] - 1) < 1e-5 and abs(coords[-1][1]) < 1e-5
    assert abs(report["duration_seconds"] - (TIMES[-1] - TIMES[0]) / FPS) < 1e-6
    for target in primitive["targets"]:
        assert doc["accessors"][target["TANGENT"]]["type"] == "VEC3"
    assert doc["accessors"][primitive["attributes"]["TANGENT"]]["type"] == "VEC4"
    check_motion(doc, blob, report, samples, MAX_ERROR, MAX_NORMAL)
    images = [view_bytes(doc, blob, doc["images"][index]["bufferView"]) for index in range(3)]
    assert images[0] == textures["base_color"] and images[1] == textures["normal"]
    orm, ao, rough, metal = (png_rgb(images[2]), *(png_rgb(textures[name]) for name in ("ao", "roughness", "metallic")))
    assert orm[0::3] == ao[0::3] and orm[1::3] == rough[0::3] and orm[2::3] == metal[0::3]
    material = doc["materials"][0]
    metal_rough = material["pbrMetallicRoughness"]
    assert metal_rough["baseColorTexture"]["index"] == 0 and material["normalTexture"]["index"] == 1
    assert material["occlusionTexture"]["index"] == metal_rough["metallicRoughnessTexture"]["index"] == 2


def check_motion(doc, blob, report, samples, metres, degrees_limit, pinned=()):
    primitive = doc["meshes"][0]["primitives"][0]
    targets = report["targets"]
    assert len(primitive["targets"]) == targets
    base_p = grouped(accessor_values(doc, blob, primitive["attributes"]["POSITION"])[0], 3)
    base_n = grouped(accessor_values(doc, blob, primitive["attributes"]["NORMAL"])[0], 3)
    deltas_p, deltas_n = [], []
    for target in primitive["targets"]:
        deltas_p.append(grouped(accessor_values(doc, blob, target["POSITION"])[0], 3))
        deltas_n.append(grouped(accessor_values(doc, blob, target["NORMAL"])[0], 3))
        # An importer can normalize each target before it evaluates the weights.
        # Principal directions alone need not describe a valid unit normal.
        for normal, offset in zip(base_n, deltas_n[-1], strict=True):
            assert abs(math.hypot(*(a + b for a, b in zip(normal, offset))) - 1) < 1e-6
    channel = doc["animations"][0]["channels"][0]
    assert channel["target"] == {"node": 0, "path": "weights"}
    sampler = doc["animations"][0]["samplers"][channel["sampler"]]
    assert sampler["interpolation"] == "LINEAR"
    times = accessor_values(doc, blob, sampler["input"])[0]
    weights = grouped(accessor_values(doc, blob, sampler["output"])[0], targets)
    assert abs(times[0]) < 1e-6 and abs(times[-1] - report["duration_seconds"]) < 1e-6
    assert weights[0] == weights[-1]
    assert report["weight_range"] == [min(map(min, weights)), max(map(max, weights))]
    assert report["max_active_targets"] == max(
        sum(a != 0 or b != 0 for a, b in zip(left, right)) for left, right in zip(weights, weights[1:]))
    posed = []
    for index, row in enumerate(weights):
        posed.append((times[index], mix(base_p, deltas_p, row), mix(base_n, deltas_n, row)))
        if index + 1 == len(weights):
            continue
        mid = tuple((row[item] + weights[index + 1][item]) / 2 for item in range(targets))
        posed.append(((times[index] + times[index + 1]) / 2, mix(base_p, deltas_p, mid), mix(base_n, deltas_n, mid)))
    worst_d = worst_a = 0.0
    for (seconds, positions, normals), sample in zip(posed, samples, strict=True):
        assert abs(seconds - sample["seconds"]) < 1e-5
        for vertex in pinned:
            assert gap(positions[vertex], sample["positions"][vertex]) < 1e-6
        worst_d = max(worst_d, *(gap(got, exp) for got, exp in zip(positions, sample["positions"], strict=True)))
        worst_a = max(worst_a, *(degrees(got, exp) for got, exp in zip(normals, sample["normals"], strict=True)))
    assert worst_d <= metres and worst_a <= degrees_limit, (worst_d, worst_a)


def check(args, root):
    quads, triangles = grid(NX, NY)
    samples = expected_samples(triangles, [((time - TIMES[0]) / FPS, surface_at(time)) for time in TIMES])
    client = McpClient(args.binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        source = root / "grid.usdc"
        client.tool("blinder_create_stage", {
            "output_path": str(source), "default_prim": "/Shot", "up_axis": "Z",
            "meters_per_unit": 0.01, "fps": FPS, "prims": stage_prims(quads),
        })
        clips, _ = client.tool("blinder_build_usd_clips", {
            "filepath": str(source), "output_dir": str(root / "clips"), "samples_per_clip": 4,
        })
        assert clips["clip_count"] >= 2 and clips["sample_times"] == len(TIMES) > 10
        surface, _ = client.tool("blinder_generate_surface", {
            "preset": "brushed_metal", "resolution": 16, "seed": 3, "output_dir": str(root / "maps"),
        })
        textures = {name: Path(path).read_bytes() for name, path in surface["files"].items()}
        assert set(textures) == {"base_color", "metallic", "roughness", "normal", "height", "ao"}
        finish = root / "looks" / "metal.usda"
        client.tool("blinder_bind_usd_finish", {
            "filepath": clips["filepath"], "output_layer": str(finish), "targets": ["/Shot/Grid"],
            "material_path": "/Shot/Looks/Metal", "pbr": surface["pbr"], "height_scale": 0.05,
        })
        packed, _ = client.tool("blinder_package_usdz", {
            "filepath": str(finish), "output_dir": str(root / "pack"), "project_root": str(root),
        })
        package = Path(packed["filepath"])
        for path in (source, root / "clips", root / "maps", root / "looks"):
            path.rename(path.with_name(path.name + ".hidden"))
        seek, _ = client.tool("blinder_sample_usd_attributes", {
            "filepath": str(package), "paths": ["/Shot/Grid.points"], "time_codes": [TIMES[0]],
            "max_array_items": 1,
        })
        point = seek["attributes"][0]["samples"][0]
        got = point["value"]["items"][0]
        expect = points_at(TIMES[0])[0]
        assert point["source"] == "valueClips" and point["value"]["length"] == NX * NY
        assert all(abs(got[axis] - expect[axis]) < 1e-5 for axis in range(3)), (got, expect)
        common = {"filepath": str(package), "prim_path": "/Shot/Grid", "max_error_m": MAX_ERROR,
                  "max_normal_degrees": MAX_NORMAL}
        rejected(client, {**common, "output_path": str(root / "no-loss.glb"), "max_targets": 4},
                 root / "no-loss.glb", "displacement")
        rejected(client, {**common, "output_path": str(root / "one-target.glb"), "max_targets": 1,
                          "allow_displacement_loss": True}, root / "one-target.glb", "budget")
        rejected(client, {**common, "output_path": str(root / "over-budget.glb"), "max_targets": 4,
                          "allow_displacement_loss": True, "budgets": {"max_triangles": 0}},
                 root / "over-budget.glb", "budget")
        glb = root / "wave.glb"
        report, _ = client.tool(TOOL, {**common, "output_path": str(glb), "max_targets": 4,
                                       "allow_displacement_loss": True})
        raw = glb.read_bytes()
        assert Path(report["filepath"]) == glb.absolute()
        assert report["sha256"] == hashlib.sha256(raw).hexdigest() and report["bytes"] == len(raw)
        assert report["samples"] == len(TIMES) and report["vertices"] == NX * NY
        assert report["triangles"] == len(triangles) and 1 <= report["targets"] <= 4
        assert report["max_error_m"] <= MAX_ERROR and report["max_normal_degrees"] <= MAX_NORMAL
        assert report["losses"] == ["Omitted height displacement"]
        resp = client.call("tools/call", {"name": TOOL, "arguments": {
            **common, "output_path": str(glb), "max_targets": 4, "allow_displacement_loss": True,
        }})
        result = resp.get("result")
        assert result and result.get("isError") and "new .glb" in result["content"][0]["text"], resp
        assert glb.read_bytes() == raw
        inspect_glb(glb, report, textures, samples, triangles)
    finally:
        client.close()
    run_consumers(args, glb, report, samples, MAX_ERROR, MAX_NORMAL)


def run_consumers(args, glb, report, samples, metres, degrees_limit):
    if not (args.consumers or args.godot):
        return
    root = glb.parent
    expected = root / "expected.json"
    expected.write_text(json.dumps({"samples": samples, "max_error_m": metres,
                                    "max_normal_degrees": degrees_limit, "targets": report["targets"]}))
    readers = Path(__file__).resolve().parent / "consumers"
    if args.consumers:
        for reader in ("usd_morph.mjs", "usd_morph_babylon.mjs"):
            subprocess.run(["node", readers / reader, glb, expected], check=True, timeout=60)
    if args.godot:
        (root / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Morph"\n')
        proc = subprocess.run([args.godot, "--headless", "--path", root, "--quit-after", "140",
                               "--script", readers / "usd_morph.gd", "--", glb, expected],
                              capture_output=True, text=True, timeout=60)
        assert not proc.returncode and "ERROR:" not in proc.stderr and "MORPH PASS" in proc.stdout, (
            proc.stdout + proc.stderr)
        print(proc.stdout)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--godot")
    with tempfile.TemporaryDirectory() as temp:
        check(parser.parse_args(), Path(temp))
    print("usd_morph ok")
