#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Example offline provider: make a finish variant of a Scene IR input."""

import json
from pathlib import Path

request = json.loads(Path("request.json").read_text())
if request["version"] != 1 or request["task"] != "finish":
    raise ValueError("Expected a version 1 finish request")
source, = request["inputs"]
scene = json.loads(Path(source["path"]).read_text())
params = request["parameters"]
material = scene["materials"][params["material"]]["pbr"]
color = params["color"]
if len(color) != 3 or not all(0 <= value <= 1 for value in color):
    raise ValueError("Expected linear RGB in [0,1]")
material["base_color"] = [*color, 1.0]
Path("variant.blinder.json").write_text(json.dumps(scene, indent=2) + "\n")
Path("result.json").write_text(json.dumps({
    "version": 1,
    "artifacts": [{"type": "scene_ir", "path": "variant.blinder.json"}],
}))
