#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Offline provider: deterministic procedural cylinder as Scene IR.

Independent of the surface and motion fixtures. Parameters are the only input.
"""

import json
import math
from pathlib import Path

request = json.loads(Path("request.json").read_text(encoding="utf-8"))
if request["version"] != 1 or request["task"] != "mesh":
    raise ValueError("Expected a version 1 mesh request")
if request["inputs"]:
    raise ValueError("Procedural mesh takes parameters only")
params = request["parameters"]
sides = params["sides"]
radius = params["radius"]
height = params["height"]
if isinstance(sides, bool) or not isinstance(sides, int) or not 3 <= sides <= 64:
    raise ValueError("Expected sides as an integer from 3 to 64")
if isinstance(radius, bool) or not isinstance(radius, (int, float)) or not 0 < float(radius) <= 10:
    raise ValueError("Expected radius in (0, 10]")
if isinstance(height, bool) or not isinstance(height, (int, float)) or not 0 < float(height) <= 10:
    raise ValueError("Expected height in (0, 10]")


def quantize(value):
    number = float(f"{float(value):.6f}")
    return 0.0 if number == 0.0 else number


verts = []
for altitude in (0.0, float(height)):
    for index in range(sides):
        theta = 2.0 * math.pi * index / sides
        verts.append([
            quantize(float(radius) * math.cos(theta)),
            quantize(float(radius) * math.sin(theta)),
            quantize(altitude),
        ])
bottom = len(verts)
verts.append([0.0, 0.0, 0.0])
top = len(verts)
verts.append([0.0, 0.0, quantize(height)])
faces = []
for index in range(sides):
    nxt = (index + 1) % sides
    faces.append([index, nxt, sides + nxt, sides + index])
    faces.append([bottom, nxt, index])
    faces.append([top, sides + index, sides + nxt])

scene = {
    "schema_version": "1.0",
    "name": "ProceduralMesh",
    "units": "meters",
    "materials": {
        "Surface": {"pbr": {"base_color": [0.62, 0.64, 0.66, 1.0], "metallic": 0.0, "roughness": 0.45}},
    },
    "objects": [{
        "name": "Shell",
        "kind": "mesh",
        "material": "Surface",
        "verts": verts,
        "faces": faces,
    }],
}
Path("mesh.blinder.json").write_text(json.dumps(scene, indent=2) + "\n", encoding="utf-8")
Path("result.json").write_text(json.dumps({
    "version": 1,
    "artifacts": [{"type": "scene_ir", "path": "mesh.blinder.json"}],
}), encoding="utf-8")
