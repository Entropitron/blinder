#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Metaball kernels, a negative element, Scene IR round trip, and mesh export.

Usage:
    python3 tests/blinder/metaball_kernels_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import math
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

_SCRIPT = r'''
import json
import math
import os
import sys

import blinder
from blinder import api, metaball, scene_ir

out = sys.argv[sys.argv.index("--") + 1]
os.makedirs(out, exist_ok=True)
blinder.ops.wm.read_factory_settings(use_empty=True)

def close(actual, expected, label, tol=1e-4):
    if abs(actual - expected) > tol:
        raise AssertionError(f"{label}: {actual} != {expected}")

def ball(kernel):
    blinder.ops.wm.read_factory_settings(use_empty=True)
    obj = api.create_metaball(
        "Probe",
        elements=[{"type": "BALL", "co": [0, 0, 0], "radius": 2.0, "stiffness": 2.0, "kernel": kernel}],
        resolution=0.5,
        kernel="DEFAULT",
    )
    return obj

# Historical cubic falloff stays the default: s * (1 - r^2/R^2)^3.
obj = ball("DEFAULT")
mb = obj.data
close(mb.evaluate_field((0.0, 0.0, 0.0)), 2.0, "default center")
close(mb.evaluate_field((1.0, 0.0, 0.0)), 2.0 * (0.75 ** 3), "default half")
close(mb.evaluate_field((2.0, 0.0, 0.0)), 0.0, "default radius")
close(mb.evaluate_field((2.5, 0.0, 0.0)), 0.0, "default outside")

# Wyvill 1986 is 1/2 at r = R/2. Hart's quintic is also 1/2 there.
obj = ball("WYVILL")
close(obj.data.evaluate_field((0.0, 0.0, 0.0)), 2.0, "wyvill center")
close(obj.data.evaluate_field((1.0, 0.0, 0.0)), 1.0, "wyvill half")
close(obj.data.evaluate_field((2.0, 0.0, 0.0)), 0.0, "wyvill radius")

obj = ball("HART")
close(obj.data.evaluate_field((1.0, 0.0, 0.0)), 1.0, "hart half")
close(obj.data.evaluate_field((2.0, 0.0, 0.0)), 0.0, "hart radius")

# Links / Nishimura: 2/3 at R/3, and 1.5*(1-t)^2 afterward.
obj = ball("LINKS")
close(obj.data.evaluate_field((2.0 / 3.0, 0.0, 0.0)), 2.0 * (2.0 / 3.0), "links join")
close(obj.data.evaluate_field((1.0, 0.0, 0.0)), 2.0 * 0.375, "links half")
close(obj.data.evaluate_field((2.0, 0.0, 0.0)), 0.0, "links radius")

# Blinn cutoff: 1 at the center, 0 at the radius, and the published remainder at half.
a = 4.0
u = 0.25
edge = math.exp(-a)
f = math.exp(-a * u) - edge * (1.0 + a - a * u)
f0 = 1.0 - edge * (1.0 + a)
obj = ball("BLINN")
close(obj.data.evaluate_field((0.0, 0.0, 0.0)), 2.0, "blinn center")
close(obj.data.evaluate_field((1.0, 0.0, 0.0)), 2.0 * (f / f0), "blinn half")
close(obj.data.evaluate_field((2.0, 0.0, 0.0)), 0.0, "blinn radius")

# An element kernel overrides the object default. DEFAULT on the element inherits.
obj = api.create_metaball(
    "Inherit",
    elements=[{"type": "BALL", "radius": 2.0, "stiffness": 2.0, "kernel": "DEFAULT"}],
    kernel="WYVILL",
)
close(obj.data.evaluate_field((1.0, 0.0, 0.0)), 1.0, "inherited wyvill")

# Other shapes still evaluate, and a negative element cuts the field.
obj = api.create_metaball(
    "Shapes",
    elements=[
        {"type": "CAPSULE", "co": [0, 0, 0], "radius": 1.0, "stiffness": 2.0, "size": [1.0, 0.0, 0.0]},
        {"type": "PLANE", "co": [4, 0, 0], "radius": 1.0, "stiffness": 2.0, "size": [0.5, 0.5, 0.0]},
        {"type": "ELLIPSOID", "co": [0, 4, 0], "radius": 1.0, "stiffness": 2.0, "size": [1.2, 0.8, 1.0]},
        {"type": "CUBE", "co": [0, 0, 4], "radius": 1.0, "stiffness": 2.0, "size": [0.4, 0.4, 0.4]},
    ],
    resolution=0.4,
)
if obj.data.evaluate_field((0.0, 0.0, 0.0)) <= 0.0:
    raise AssertionError("capsule center should be inside the field")

obj = api.create_metaball(
    "Hole",
    elements=[
        {"type": "BALL", "co": [0, 0, 0], "radius": 2.0, "stiffness": 2.0},
        {"type": "BALL", "co": [0.6, 0, 0], "radius": 1.0, "stiffness": 2.0, "negative": True},
    ],
    resolution=0.25,
)
solid = api.create_metaball(
    "Solid",
    elements=[{"type": "BALL", "co": [0, 0, 0], "radius": 2.0, "stiffness": 2.0}],
)
hole = obj.data.evaluate_field((0.6, 0.0, 0.0))
filled = solid.data.evaluate_field((0.6, 0.0, 0.0))
if not hole < filled:
    raise AssertionError(f"negative element did not cut the field: {hole} vs {filled}")

depsgraph = blinder.context.evaluated_depsgraph_get()
evaluated = obj.evaluated_get(depsgraph)
mesh = evaluated.to_mesh()
if mesh is None or len(mesh.polygons) < 1:
    raise AssertionError("negative metaball did not tessellate")
evaluated.to_mesh_clear()

# Element position and radius animate, and Scene IR keeps the keys.
scene = {
    "schema_version": "1.0",
    "objects": [{
        "name": "Blob",
        "kind": "metaball",
        "params": {
            "threshold": 0.6,
            "resolution": 0.3,
            "kernel": "DEFAULT",
            "elements": [{
                "type": "BALL",
                "co": [0, 0, 0],
                "radius": 1.5,
                "stiffness": 2.0,
                "kernel": "HART",
                "keys": [
                    {"frame": 1, "co": [0, 0, 0], "radius": 1.5},
                    {"frame": 10, "co": [1, 0, 0], "radius": 2.0},
                ],
            }, {
                "type": "BALL",
                "co": [0.4, 0, 0],
                "radius": 0.8,
                "stiffness": 2.0,
                "negative": True,
            }],
        },
    }],
}
scene_ir.compile_scene_ir(scene)
blinder.context.scene.frame_set(10)
moved = blinder.data.objects["Blob"].data.elements[0]
close(float(moved.co[0]), 1.0, "animated co", tol=1e-3)
close(float(moved.radius), 2.0, "animated radius", tol=1e-3)

path = os.path.join(out, "blob.blinder.json")
scene_ir.save_scene_ir(path)
saved = json.loads(open(path, encoding="utf-8").read())
blob = next(item for item in saved["objects"] if item["name"] == "Blob")
if blob["kind"] != "metaball":
    raise AssertionError(blob)
keys = blob["params"]["elements"][0].get("keys") or []
if len(keys) < 2:
    raise AssertionError(f"saved keys missing: {blob['params']}")
if blob["params"]["elements"][0]["kernel"] != "HART":
    raise AssertionError(blob["params"]["elements"][0])
if not blob["params"]["elements"][1]["negative"]:
    raise AssertionError("negative flag was not saved")

blinder.ops.wm.read_factory_settings(use_empty=True)
scene_ir.load_scene_ir(path)
blinder.context.scene.frame_set(10)
loaded = blinder.data.objects["Blob"].data.elements[0]
close(float(loaded.co[0]), 1.0, "loaded animated co", tol=1e-3)
close(float(loaded.radius), 2.0, "loaded animated radius", tol=1e-3)

usd = os.path.join(out, "blob.usda")
gltf = os.path.join(out, "blob.glb")
api.export_usd(usd, targets=["Blob"])
api.export_gltf(gltf, targets=["Blob"])
usd_text = open(usd, encoding="utf-8").read()
if "def Mesh" not in usd_text and "point3f[] points" not in usd_text:
    raise AssertionError("USD export has no tessellated mesh")
print("METABALL_OK")
'''


def _glb_mesh_count(path: Path) -> int:
    data = path.read_bytes()
    if data[:4] != b"glTF":
        raise AssertionError("export is not a GLB")
    json_len = struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20 : 20 + json_len])
    meshes = doc.get("meshes") or []
    prims = sum(len(mesh.get("primitives") or []) for mesh in meshes)
    if prims < 1:
        raise AssertionError(f"glTF has no mesh primitives: {doc.keys()}")
    return prims


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: metaball_kernels_test.py BLINDER", file=sys.stderr)
        return 2
    blinder_bin = sys.argv[1]
    with tempfile.TemporaryDirectory(prefix="metaball_kernels_") as tmp:
        script = Path(tmp) / "run.py"
        script.write_text(_SCRIPT, encoding="utf-8")
        proc = subprocess.run(
            [blinder_bin, "--background", "--factory-startup", "--python-exit-code", "1", "--python", str(script), "--", tmp],
            check=False,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0 or "METABALL_OK" not in proc.stdout:
            sys.stderr.write(proc.stdout)
            sys.stderr.write(proc.stderr)
            return 1
        prims = _glb_mesh_count(Path(tmp) / "blob.glb")
        print(f"[PASS] metaball_kernels_test gltf_primitives={prims}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
