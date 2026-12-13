#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compare joint-scale deformation in the source file, imported rig and Three.js."""

import argparse
import json
import math
from pathlib import Path
import struct
import subprocess
import tempfile

from agent_e2e_test import McpClient
from gltf_animation_test import _hermite
from gltf_core_test import glb

CHILD = (.4, .25, .7)
OFFSET = (.2, .1, .35)
TIMES = [i / 96 for i in range(97)]
ZERO, ONE, TWO = (0, 0, 0), (1, 1, 1), (2, 2, 2)
# Each triple is an incoming slope, key and outgoing slope. One second per segment.
STRETCH = (ZERO, ONE, (2, 0, 0), (0, 2, 0), (2, .5, .25), ZERO)
TANGENT = (ZERO, ONE, (-1, 2, 3), ONE, ONE, ZERO)
UNIFORM = (ZERO, ONE, TWO, TWO, TWO, ZERO)


def fixture(keys, child, leaf, pointer):
    data, views, accessors = bytearray(), [], []

    def add(rows, kind, *, target=None, bounds=False, joints=False):
        values = [v for row in rows for v in row]
        raw = struct.pack(f"<{len(values)}{'B' if joints else 'f'}", *values)
        view = {"buffer": 0, "byteOffset": len(data), "byteLength": len(raw)}
        if target:
            view["target"] = target
        views.append(view)
        data.extend(raw)
        accessor = {"bufferView": len(views)-1, "componentType": 5121 if joints else 5126,
                    "type": kind, "count": len(rows)}
        if bounds:
            accessor.update(min=list(map(min, zip(*rows))), max=list(map(max, zip(*rows))))
        accessors.append(accessor)
        return len(accessors)-1

    # One triangle on the parent and one with a vertex offset from the child pivot.
    points = [(.3, 0, 0), (0, .4, 0), (0, 0, .5), (.2, .15, -.25), child,
              tuple(a+b for a, b in zip(child, OFFSET))]
    attrs = {"POSITION": add(points, "VEC3", target=34962, bounds=True),
             "JOINTS_0": add([(0, 0, 0, 0)]*5 + [(1, 0, 0, 0)], "VEC4", target=34962, joints=True),
             "WEIGHTS_0": add([(1, 0, 0, 0)]*6, "VEC4", target=34962)}
    binds = [(1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -x, -y, -z, 1) for x, y, z in (ZERO, child)]
    node = 2 if leaf else 1
    target = {"node": node, "path": "scale"}
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0, 3]}],
           "nodes": [{"name": "Arm", "children": [1]}, {"name": "Parent", "children": [2]},
                     {"name": "Child", "translation": child}, {"name": "Skin", "mesh": 0, "skin": 0}],
           "skins": [{"skeleton": 0, "joints": [1, 2], "inverseBindMatrices": add(binds, "MAT4")}],
           "meshes": [{"primitives": [{"attributes": attrs}]}], "accessors": accessors, "bufferViews": views}
    if pointer:
        doc["extensionsUsed"] = ["KHR_animation_pointer"]
        doc["nodes"][node]["scale"] = ONE
        target = {"path": "pointer", "extensions": {"KHR_animation_pointer": {"pointer": f"/nodes/{node}/scale"}}}
    if len(keys) == 1:
        doc["nodes"][node]["scale"] = keys[0]
    else:
        sampler = {"input": add([(0,), (1,)], "SCALAR", bounds=True), "output": add(keys, "VEC3"),
                   "interpolation": "CUBICSPLINE"}
        doc["animations"] = [{"channels": [{"sampler": 0, "target": target}], "samplers": [sampler]}]
    doc["buffers"] = [{"byteLength": len(data)}]

    def pose(t):
        scale = keys[0] if len(keys) == 1 else [_hermite(a, b, m, n, t) for a, m, n, b in zip(*keys[1:5])]
        if leaf:
            return points[:-1] + [[c+s*d for c, s, d in zip(child, scale, OFFSET)]]
        return [[s*p for s, p in zip(scale, point)] for point in points]

    return glb(doc, bytes(data)), [pose(t) for t in TIMES]


def check(client, path, keys, warning, *, child=CHILD, leaf=False, pointer=False, heuristic="FORTUNE"):
    source, expected = fixture(keys, child, leaf, pointer)
    path.write_bytes(source)
    args = {"filepath": str(path)}
    probe = {**args, "node": 3, "seconds": TIMES, "vertices": list(range(6))}
    if len(keys) > 1:
        probe["animation"] = 0
    probes = client.tool("blinder_sample_gltf_vertices", probe)[0]["positions"]
    if heuristic:
        args["options"] = {"bone_heuristic": heuristic}
    report = client.tool("blinder_import_asset", args)[0]
    warnings = [r["message"] for r in report["reports"] if r["type"] == "WARNING"]
    result = client.tool("blinder_run_python", {"code": f"""
scene = blinder.context.scene
arm = blinder.data.objects['Arm']
bone = arm.data.bones['Parent']
aim = list((bone.tail - bone.head).normalized())
graph = blinder.context.evaluated_depsgraph_get()
samples = []
for t in {TIMES!r}:
    frame = t * scene.render.fps / scene.render.fps_base
    scene.frame_set(int(frame), subframe=frame % 1)
    obj = blinder.data.objects['Skin'].evaluated_get(graph)
    samples.append([[v.x, v.z, -v.y] for v in (obj.matrix_world @ p.co for p in obj.data.vertices)])
result = [aim, samples]
blinder.clear_scene()
"""})[0]
    assert result["ok"], result
    aim, samples = result["result"]
    for label, frames in (("source", probes), ("imported", samples)):
        peak = max(math.dist(a, b) for row, ref in zip(frames, expected, strict=True)
                   for a, b in zip(row, ref, strict=True))
        assert peak < 1e-5, (path.name, label, peak)
        print(path.name, label, "peak", peak, "m")
    assert len(warnings) == int(bool(warning)), warnings
    if warning:
        assert warning in warnings[0] and "non-uniform scale" in warnings[0], warnings
    if heuristic == "FORTUNE" and warning != "Parent":
        x, y, z = child
        assert math.dist(aim, [c / math.hypot(*child) for c in (x, -z, y)]) < 1e-5, aim
    elif not heuristic:
        assert math.dist(aim, [0, 0, 1]) < 1e-5, aim
    return {"file": path.name, "samples": list(zip(TIMES, expected))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        client = McpClient(args.binary)
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            check(client, root / "default.glb", STRETCH, None, heuristic=None)
            check(client, root / "static.glb", [(2, .5, .25)], "Parent")
            check(client, root / "pointer.glb", STRETCH, "Parent", pointer=True)
            cases = [
                check(client, root / "uniform.glb", UNIFORM, None),
                check(client, root / "parent.glb", STRETCH, "Parent"),
                check(client, root / "slopes.glb", TANGENT, "Parent"),
                check(client, root / "leaf.glb", TANGENT, "Child", leaf=True),
                # The aim mixes X and Z, so only that pair must agree.
                check(client, root / "planar.glb", (ZERO, ONE, ZERO, ZERO, (2, 1, 2), ZERO),
                      None, child=(.4, 0, -.7)),
                check(client, root / "unequal.glb", (ZERO, ONE, ZERO, ZERO, (2, 2, 1), ZERO),
                      "Parent", child=(.4, 0, -.7)),
            ]
        finally:
            client.close()
        if args.consumers:
            manifest = root / "expected.json"
            manifest.write_text(json.dumps(cases))
            subprocess.run(["node", Path(__file__).parent / "consumers/gltf_bone_scale.mjs", manifest],
                           check=True, timeout=60)


if __name__ == "__main__":
    main()
