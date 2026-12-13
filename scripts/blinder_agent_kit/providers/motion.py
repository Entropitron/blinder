#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Offline provider: deterministic procedural keyframes as Scene IR.

Independent of the surface and mesh fixtures. Parameters are the only input.
"""

import json
from pathlib import Path

request = json.loads(Path("request.json").read_text(encoding="utf-8"))
if request["version"] != 1 or request["task"] != "motion":
    raise ValueError("Expected a version 1 motion request")
if request["inputs"]:
    raise ValueError("Procedural motion takes parameters only")
params = request["parameters"]
samples = params["samples"]
degrees = params["degrees"]
axis = str(params["axis"]).upper()
if isinstance(samples, bool) or not isinstance(samples, int) or not 2 <= samples <= 120:
    raise ValueError("Expected samples as an integer from 2 to 120")
if isinstance(degrees, bool) or not isinstance(degrees, (int, float)) or not -360 <= float(degrees) <= 360:
    raise ValueError("Expected degrees in [-360, 360]")
if axis not in ("X", "Y", "Z"):
    raise ValueError("Expected axis X, Y, or Z")


def quantize(value):
    number = float(f"{float(value):.6f}")
    return 0.0 if number == 0.0 else number


axis_index = {"X": 0, "Y": 1, "Z": 2}[axis]
keyframes = []
for index in range(samples):
    angle = quantize(float(degrees) * index / (samples - 1))
    rotation = [0.0, 0.0, 0.0]
    rotation[axis_index] = angle
    keyframes.append({"frame": 1 + index, "rotation_degrees": rotation})

scene = {
    "schema_version": "1.0",
    "name": "ProceduralMotion",
    "units": "meters",
    "objects": [
        {"name": "Pivot", "kind": "empty", "location": [0.0, 0.0, 0.0]},
        {
            "name": "Marker",
            "kind": "cube",
            "parent": "Pivot",
            "params": {"size": 0.1},
            "location": [0.2, 0.0, 0.0],
        },
    ],
    "animation": [{
        "type": "keyframes",
        "target": "Pivot",
        "interpolation": "LINEAR",
        "frame_start": 1,
        "frame_end": samples,
        "keyframes": keyframes,
    }],
}
Path("motion.blinder.json").write_text(json.dumps(scene, indent=2) + "\n", encoding="utf-8")
Path("result.json").write_text(json.dumps({
    "version": 1,
    "artifacts": [{"type": "scene_ir", "path": "motion.blinder.json"}],
}), encoding="utf-8")
