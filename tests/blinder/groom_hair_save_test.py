#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blender Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Saving a hand-built hair_curves datablock must not segfault.

A curves object built with add_curves, positions, radius, curve id, and a
surface attachment is not a live groom. The file has to write, reload, and
write again with the same strands. A groom that carries blinder_groom still
refuses the save.

Usage:
    python3 tests/blinder/groom_hair_save_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
import time
from typing import Any


MARKER = "BLINDER_GROOM_HAIR_SAVE_JSON:"

INNER = r"""
import json
import os
import tempfile

import blinder
from blinder.groom import groom_on_surface

MARKER = "BLINDER_GROOM_HAIR_SAVE_JSON:"
POSITIONS = [
    (0.0, 0.0, 0.0),
    (0.0, 0.0, 0.02),
    (0.0, 0.01, 0.04),
    (0.0, 0.0, 0.06),
    (0.2, 0.0, 0.0),
    (0.2, 0.0, 0.03),
    (0.2, 0.0, 0.05),
]
CURVE_IDS = [7, 9]
UVS = [0.25, 0.75, 0.5, 0.5]


def link(obj):
    collection = blinder.context.scene.collection
    if obj.name not in collection.objects:
        collection.objects.link(obj)
    return obj


def uv_quad():
    mesh = blinder.data.meshes.new("SaveSurface")
    mesh.from_pydata(
        [(-1.0, -1.0, 0.0), (1.0, -1.0, 0.0), (1.0, 1.0, 0.0), (-1.0, 1.0, 0.0)],
        [],
        [(0, 1, 2, 3)],
    )
    mesh.uv_layers.new(name="UVMap")
    return link(blinder.data.objects.new("SaveSurface", mesh))


def hand_built(surface):
    curves = blinder.data.hair_curves.new("HandHair")
    curves.add_curves([4, 3])
    curves.set_types(type="POLY")
    flat = []
    for point in POSITIONS:
        flat.extend(point)
    curves.points.foreach_set("position", flat)
    curves.points.foreach_set("radius", [0.001] * len(POSITIONS))
    curve_id = curves.attributes.new("curve_id", "INT", "CURVE")
    curve_id.data.foreach_set("value", list(CURVE_IDS))
    uv = curves.attributes.new("surface_uv_coordinate", "FLOAT2", "CURVE")
    uv.data.foreach_set("vector", list(UVS))
    curves.surface = surface
    curves.surface_uv_map = "UVMap"
    material = blinder.data.materials.new("HandHairMat")
    curves.materials.append(material)
    obj = link(blinder.data.objects.new("HandHair", curves))
    if "blinder_groom" in obj.keys():
        raise RuntimeError("hand-built curves were marked as a groom")
    return obj


def try_save(path):
    try:
        result = blinder.ops.wm.save_as_mainfile(
            filepath=path, check_existing=False, compress=False
        )
    except RuntimeError as exc:
        return {
            "raised": True,
            "message": str(exc),
            "result": [],
            "exists": os.path.isfile(path),
            "size": os.path.getsize(path) if os.path.isfile(path) else 0,
        }
    return {
        "raised": False,
        "message": "",
        "result": sorted(str(item) for item in result),
        "exists": os.path.isfile(path),
        "size": os.path.getsize(path) if os.path.isfile(path) else 0,
    }


def read_curves(obj):
    data = obj.data
    positions = [0.0] * (len(data.points) * 3)
    data.points.foreach_get("position", positions)
    radius = [0.0] * len(data.points)
    data.points.foreach_get("radius", radius)
    ids = [0] * len(data.curves)
    data.attributes["curve_id"].data.foreach_get("value", ids)
    uvs = [0.0] * (len(data.curves) * 2)
    data.attributes["surface_uv_coordinate"].data.foreach_get("vector", uvs)
    return {
        "curves": len(data.curves),
        "points": len(data.points),
        "positions": [round(float(value), 6) for value in positions],
        "radius": [round(float(value), 6) for value in radius],
        "ids": list(ids),
        "uvs": [round(float(value), 6) for value in uvs],
        "surface": data.surface.name if data.surface is not None else "",
        "uv_map": str(data.surface_uv_map or ""),
        "material": data.materials[0].name if len(data.materials) else "",
        "groom": "blinder_groom" in obj.keys(),
    }


def main():
    blinder.ops.wm.read_factory_settings(use_empty=True)
    directory = tempfile.mkdtemp(prefix="blinder_hair_save_")
    surface = uv_quad()
    hand_built(surface)
    first_path = os.path.join(directory, "hand.blend")
    saved = try_save(first_path)
    if saved["raised"] or not saved["exists"]:
        raise RuntimeError(f"hand-built curves did not save: {saved}")

    blinder.ops.wm.open_mainfile(filepath=first_path)
    loaded = read_curves(blinder.data.objects["HandHair"])
    again_path = os.path.join(directory, "hand_again.blend")
    saved_again = try_save(again_path)

    groom = groom_on_surface(loaded["surface"], count=4, points=3, length=0.05, fall=0.0, seed=2)
    refused = try_save(os.path.join(directory, "groom.blend"))
    print(MARKER + json.dumps({
        "saved": saved,
        "loaded": loaded,
        "saved_again": saved_again,
        "groom": groom["groom"],
        "refused": refused,
    }))


main()
"""


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 180) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_hair_save_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(source).lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _saved(payload: dict[str, Any]) -> None:
    assert payload["raised"] is False, payload
    assert "FINISHED" in payload["result"], payload
    assert payload["exists"] is True, payload
    assert payload["size"] > 0, payload


def test_hand_built_hair_save(blinder_bin: str) -> None:
    ast.parse(textwrap.dedent(INNER).lstrip("\n"))
    result = launch_script(blinder_bin, INNER)
    _saved(result["saved"])
    _saved(result["saved_again"])
    loaded = result["loaded"]
    expected = [round(float(value), 6) for point in POSITIONS for value in point]
    assert loaded["curves"] == 2, result
    assert loaded["points"] == 7, result
    assert loaded["positions"] == expected, result
    assert loaded["ids"] == CURVE_IDS, result
    assert loaded["uvs"] == UVS, result
    assert loaded["radius"] == [0.001] * 7, result
    assert loaded["surface"] == "SaveSurface", result
    assert loaded["uv_map"] == "UVMap", result
    assert loaded["material"] == "HandHairMat", result
    assert loaded["groom"] is False, result
    assert result["groom"], result
    refused = result["refused"]
    assert refused["raised"] is True, refused
    assert "does not save .blend files while hair grooms are in the scene" in refused["message"], refused
    assert refused["exists"] is False, refused


# The inner script and the assertions share these tables.
POSITIONS = [
    (0.0, 0.0, 0.0),
    (0.0, 0.0, 0.02),
    (0.0, 0.01, 0.04),
    (0.0, 0.0, 0.06),
    (0.2, 0.0, 0.0),
    (0.2, 0.0, 0.03),
    (0.2, 0.0, 0.05),
]
CURVE_IDS = [7, 9]
UVS = [0.25, 0.75, 0.5, 0.5]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    started = time.monotonic()
    test_hand_built_hair_save(args.blinder)
    elapsed = time.monotonic() - started
    print(f"groom_hair_save_test: ok ({elapsed:.1f}s)")


if __name__ == "__main__":
    main()
