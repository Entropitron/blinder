#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Evaluate neutral-key morphs, nonuniform scale and a signed cubic joint in world space."""

import argparse
import json
import math
from pathlib import Path
import struct
import subprocess
import tempfile

from agent_e2e_test import McpClient
from gltf_animation_test import _hermite, fixture
from gltf_core_test import glb


SHAPE = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
WIDE = [(1, 0, 0), (0, 1, 0), (0, 0, 1)]
TALL = [(0, 0, 1), (1, 0, 0), (0, 1, 0)]
RAIL = WIDE
FLAG = [(.3, 0, 0), (0, .4, 0), (0, 0, .5)]


def unit(q):
    length = math.hypot(*q)
    return tuple(x / length for x in q)


# Both adjacent quaternion pairs have negative dot products, but are not
# antipodes. Flipping a sign changes the path even if all key poses match.
ROTATION = [
    (0, 0, 0, 0), (0, 0, 0, 1), (.8, -.55, .25, -.7),
    (-.45, .6, -.3, .5), unit((.25, -.45, .15, -.55)), (.35, -.4, .55, -.25),
    (.2, .3, -.45, .15), unit((-.1, .2, .3, .4)), (0, 0, 0, 0),
]
TRANSLATION = [
    (0, 0, 0), (0, 0, 0), (.6, -.4, .3),
    (-.5, .35, .2), (.2, -.15, .1), (.25, .45, -.3),
    (-.4, .15, .5), (-.05, .25, -.2), (0, 0, 0),
]


def skinned(seconds, linear=False):
    """Single joint, unit weights, identity bind. Normalize after interpolation."""
    index, start, span = (0, 0, .25) if seconds < .25 else (3, .25, .75)
    u = min(1, (seconds - start) / span)

    def evaluate(rows):
        return [_hermite(a, b, m*span, n*span, u) for a, m, n, b in zip(*rows[index+1:index+5])]

    if linear:
        angle = swing(seconds) / 2
        x, y, z, w = 0, math.sin(angle), 0, math.cos(angle)
    else:
        x, y, z, w = unit(evaluate(ROTATION))
    dx, dy, dz = evaluate(TRANSLATION)
    result = []
    for a, b, c in FLAG:
        tx, ty, tz = 2*(y*c-z*b), 2*(z*a-x*c), 2*(x*b-y*a)
        result.append([a + w*tx + y*tz - z*ty + dx,
                       -(c + w*tz + x*ty - y*tx + dz),
                       b + w*ty + z*tx - x*tz + dy])
    return result


def swing(seconds):
    # A half turn, a hold, then a 120 degree reversal at a different speed.
    return math.pi * (min(1, seconds / .25) - 2/3 * max(0, seconds - .75) / 1.75)


def cubic_clip(slope=4, linear=False):
    """Hand-pack the GLB independently of the clip writer."""
    data, views, accessors = bytearray(), [], []

    def add(rows, kind, vertex=False, bounds=False, joints=False):
        values = [x for row in rows for x in row]
        raw = struct.pack(f"<{len(values)}{'B' if joints else 'f'}", *values)
        view = {"buffer": 0, "byteOffset": len(data), "byteLength": len(raw)}
        if vertex:
            view["target"] = 34962
        views.append(view)
        data.extend(raw)
        accessor = {"bufferView": len(views)-1, "componentType": 5121 if joints else 5126, "type": kind,
                    "count": len(values) if kind == "SCALAR" else len(rows)}
        if vertex or bounds:
            accessor.update(min=list(map(min, zip(*rows))), max=list(map(max, zip(*rows))))
        accessors.append(accessor)
        return len(accessors)-1

    positions, wide, tall, rail = [add(rows, "VEC3", vertex=True) for rows in (SHAPE, WIDE, TALL, RAIL)]
    times = add([[0], [.5], [2.5]], "SCALAR", bounds=True)
    # A flat half second, then a two-second arc entirely due to tangents.
    def curve(kind, value, outgoing, incoming):
        zero = [0] * len(value)
        return add([zero, value, zero, zero, value, outgoing, incoming, value, zero], kind)

    weights = curve("SCALAR", [0, 0], [slope, 0], [0, slope])
    translation = curve("VEC3", [0]*3, [2, -.5, 1], [-1, 1, .5])
    scale = curve("VEC3", [1]*3, [-.5, .25, -.25], [.25, -.25, .5])
    joint_times = add([[0], [.25], [1]], "SCALAR", bounds=True)
    if linear:
        turn_times = add([[0], [.25], [.75], [2.5]], "SCALAR", bounds=True)
        rotation = add([(0, 0, 0, 1), (0, 1, 0, 0), (0, -1, 0, 0), (0, -.5, 0, -math.sqrt(.75))], "VEC4")
    else:
        turn_times = joint_times
        rotation = add(ROTATION, "VEC4")
    shift = add(TRANSLATION, "VEC3")
    flag = {"POSITION": add(FLAG, "VEC3", vertex=True),
            "JOINTS_0": add([[0]*4]*3, "VEC4", vertex=True, joints=True),
            "WEIGHTS_0": add([[1, 0, 0, 0]]*3, "VEC4", vertex=True)}
    tracks = [(times, weights), (times, translation), (times, scale), (turn_times, rotation), (joint_times, shift)]
    channels = [(0, 0, "weights"), (1, 0, "translation"), (2, 0, "scale"), (1, 1, "translation"),
                (2, 1, "scale"), (3, 2, "rotation"), (4, 2, "translation")]
    if linear:
        channels.append((3, 1, "rotation"))
    return glb({
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0, 1, 2, 3]}],
        "nodes": [{"name": "Shape", "mesh": 0}, {"name": "Rail", "mesh": 1},
                  {"name": "Joint"}, {"name": "Flag", "mesh": 2, "skin": 0}],
        "skins": [{"joints": [2], "skeleton": 2}],
        "meshes": [
            {"weights": [0, 0], "primitives": [{"attributes": {"POSITION": positions},
                                                "targets": [{"POSITION": wide}, {"POSITION": tall}]}]},
            {"primitives": [{"attributes": {"POSITION": rail}}]},
            {"primitives": [{"attributes": flag}]},
        ],
        "animations": [{
            "samplers": [{"input": stamps, "interpolation": "LINEAR" if linear and output == rotation else "CUBICSPLINE",
                          "output": output}
                         for stamps, output in tracks],
            "channels": [{"sampler": i, "target": {"node": node, "path": path}}
                         for i, node, path in channels],
        }],
        "buffers": [{"byteLength": len(data)}], "bufferViews": views, "accessors": accessors,
    }, bytes(data))


def expected(seconds, linear=False):
    u = max(0, (seconds - .5) / 2)
    a, b = 2*u*(1-u)**2, -2*u*u*(1-u)
    weights = [4*a, 4*b]
    scale = [1-.5*a+.25*b, 1+.25*a-.25*b, 1-.25*a+.5*b]
    origin = [2*a-b, -.5*a+b, a+.5*b]

    def world(local, turn=0):
        x, y, z = [s*v for s, v in zip(scale, local)]
        c, s = math.cos(turn), math.sin(turn)
        return [c*x+s*z+origin[0], s*x-c*z-origin[2], y+origin[1]]

    shape = [world([p + 4*a*w + 4*b*t for p, w, t in zip(base, wide, tall)])
             for base, wide, tall in zip(SHAPE, WIDE, TALL)]
    return {"seconds": seconds, "weights": weights, "Shape": shape,
            "Rail": [world(v, swing(seconds) if linear else 0) for v in RAIL], "Flag": skinned(seconds, linear)}


def check_file(client, path, samples, consumers, *, compressed=False):
    data = path.read_bytes()
    doc = json.loads(data[20:20 + struct.unpack_from("<I", data, 12)[0]])
    nodes = {n["name"]: i for i, n in enumerate(doc["nodes"])}
    if compressed:
        assert "EXT_meshopt_compression" in doc["extensionsRequired"]
    peak = 0.
    for name in ("Shape", "Rail", "Flag"):
        result = client.tool("blinder_sample_gltf_vertices", {
            "filepath": str(path), "animation": 0, "node": nodes[name], "vertices": [0, 1, 2],
            "seconds": [row["seconds"] for row in samples],
        })[0]
        for row, ref in zip(result["positions"], samples, strict=True):
            for (x, y, z), want in zip(row, ref[name], strict=True):
                error = math.dist([x, -z, y], want)
                # The compressed skin has quantized positions and translation.
                limit = .0004 if compressed and name == "Flag" else 1e-6
                assert error < limit, (path.name, name, ref["seconds"], error)
                peak = max(peak, error)
    print(path.name, "native vertex probes, peak", peak, "m")
    if consumers:
        oracle = path.with_suffix(".json")
        oracle.write_text(json.dumps(samples))
        subprocess.run(["node", Path(__file__).parent / "consumers/gltf_cubic_import.mjs", path, oracle], check=True)
    return doc


def rotation_curves(client, path, doc):
    clip, = doc["animations"]
    curves = {}
    for channel in clip["channels"]:
        if channel["target"]["path"] != "rotation":
            continue
        name = doc["nodes"][channel["target"]["node"]]["name"]
        sampler = clip["samplers"][channel["sampler"]]
        assert sampler["interpolation"] == "CUBICSPLINE", sampler
        if "EXT_meshopt_compression" in doc.get("extensionsRequired", []):
            for field, stride in (("input", 4), ("output", 16)):
                accessor = doc["accessors"][sampler[field]]
                view = doc["bufferViews"][accessor["bufferView"]]
                codec = view["extensions"]["EXT_meshopt_compression"]
                assert codec["byteStride"] == stride and codec.get("filter", "NONE") == "NONE", codec
        curves[name] = [client.tool("blinder_read_gltf_accessor", {
            "filepath": str(path), "index": sampler[field], "raw": True,
        })[0]["values"] for field in ("input", "output")]
    return curves


def check_time_scales(binary, root):
    # A small per-frame angular slope accumulates over two minutes. Two
    # translation keys 2 ms apart used to collapse to the same meshopt time.
    base, source, dest = (root / (name + ".glb") for name in ("base", "slow", "packed"))
    base.write_bytes(fixture())
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        revision = client.tool("blinder_inspect_gltf", {"filepath": str(base)})[0]["sha256"]
        channels = [
            {"path": "/nodes/0/rotation", "times": [0, 120], "interpolation": "CUBICSPLINE",
             "values": [[0]*4, [.5]*4, [.004, .005, -.003, .002],
                        [-.001, .001, .002, .004], [.5, -.5, .5, -.5], [0]*4]},
            {"path": "/nodes/0/translation", "times": [0, 8, 8.002, 120],
             "values": [[0]*3, [0]*3, [1, 0, 0], [1, 0, 0]]},
        ]
        client.tool("blinder_derive_gltf", {
            "filepath": str(base), "output": str(source), "expected_sha256": revision,
            "add_animation": {"name": "Turn", "channels": channels},
        })
        client.tool("blinder_import_asset", {"filepath": str(source)})
        client.tool("blinder_export_asset", {
            "filepath": str(dest), "profile": "gltf_meshopt",
            "options": {"export_animation_mode": "ACTIONS", "export_force_sampling": False, "export_apply": False},
        })
        samples = {"animation": 0, "node": 0, "vertices": [1, 2], "seconds": [0, 8, 8.001, 8.002, 30, 60, 90, 120]}
        before, after = [client.tool("blinder_sample_gltf_vertices", {
            **samples, "filepath": str(path),
        })[0]["positions"] for path in (source, dest)]
        assert .49 < math.dist(before[1][0], before[2][0]) < .51
        peak = max(math.dist(a, b) for row, ref in zip(after, before, strict=True)
                   for a, b in zip(row, ref, strict=True))
        assert peak < 1e-6, peak
        print("Slow turn and closely spaced translation keys, peak", peak, "m")
    finally:
        client.close()


def check(binary, root, consumers, linear):
    path = root / "cubic.glb"
    path.write_bytes(cubic_clip(linear=linear))
    samples = [expected(i / 48, linear) for i in range(121)]
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        check_file(client, path, samples, consumers)
        client.tool("blinder_import_asset", {"filepath": str(path)})
        for profile in ("gltf_glb", "gltf_meshopt"):
            dest = root / (profile + ".glb")
            client.tool("blinder_export_asset", {
                "filepath": str(dest), "profile": profile, "auto_uv": False, "qa_enabled": False,
                "options": {"export_force_sampling": False, "export_animation_mode": "ACTIONS",
                            "export_apply": False, "export_armature_object_remove": True},
            })
            compressed = profile == "gltf_meshopt"
            doc = check_file(client, dest, samples, consumers, compressed=compressed)
            curves = rotation_curves(client, dest, doc)
            if not compressed:
                assert set(curves) == ({"Joint", "Rail"} if linear else {"Joint"})
                assert all(len(times) == (16 if linear else 3) for times, _ in curves.values())
                plain = curves
            else:
                # Both the knot times and signed (in, key, out) rows must
                # survive compression, not just the orientations at keys.
                assert curves == plain
    finally:
        client.close()
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        report = client.tool("blinder_import_asset", {"filepath": str(path)})[0]
        assert not report["reports"], report
        payload = client.tool("blinder_run_python", {"code": """
scene = blinder.context.scene
graph = blinder.context.evaluated_depsgraph_get()
result = []
for i in range(121):
    frame = i * scene.render.fps / (48 * scene.render.fps_base)
    scene.frame_set(int(frame), subframe=frame % 1)
    row = {}
    for name in ("Shape", "Rail", "Flag"):
        obj = blinder.data.objects[name].evaluated_get(graph)
        row[name] = [list(obj.matrix_world @ v.co) for v in obj.data.vertices]
    row["weights"] = [key.value for key in blinder.data.objects["Shape"].data.shape_keys.key_blocks[1:]]
    result.append(row)
"""})[0]
        assert payload["ok"], payload
        peak = 0.
        for row, ref in zip(payload["result"], samples, strict=True):
            assert math.dist(row["weights"], ref["weights"]) < 1e-5, (row["weights"], ref)
            for name in ("Shape", "Rail", "Flag"):
                for got, want in zip(row[name], ref[name], strict=True):
                    gap = math.dist(got, want)
                    assert gap < 1e-5, (name, ref["seconds"], got, want)
                    peak = max(peak, gap)
        print("Blinder: 121 morph, TRS and skin poses,", "SLERP" if linear else "cubic", "peak", peak, "m")
        if linear:
            return
        # These zero-valued keys reach ±11.85 between keys. A successful
        # import must report the scene kernel's narrower playback range.
        extreme = root / "overshoot.glb"
        extreme.write_bytes(cubic_clip(slope=40))
        report = client.tool("blinder_import_asset", {"filepath": str(extreme)})[0]
        warnings = [entry["message"] for entry in report["reports"] if entry["type"] == "WARNING"]
        assert len(warnings) == 2 and all("clips to [-10, 10]" in message for message in warnings), report
    finally:
        client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        check_time_scales(args.binary, Path(tmp))
        for linear in (False, True):
            check(args.binary, Path(tmp), args.consumers, linear)
