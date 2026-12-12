#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tile and weave presets, the height-to-normal preset, and a shared lightmap atlas.

Usage:
    python3 tests/blinder/texture_lightmap_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
import time
from typing import Any


MARKER = "BLINDER_TEXTURE_LIGHTMAP_JSON:"

LIGHTMAP_SCENE = {
    "schema_version": "1.0",
    "auto_uv": False,
    "lightmap": {
        "names": ["A", "B"],
        "layer": "Lightmap",
        "margin": 0.02,
        "density": 32,
        "texture_size": 256,
    },
    "texture_presets": [
        {"kind": "tiles", "seed": 1},
        {"kind": "weave", "seed": 1},
    ],
    "objects": [
        {"name": "A", "kind": "cube", "params": {"size": 1.0}, "auto_uv": False},
        {
            "name": "B",
            "kind": "cube",
            "params": {"size": 1.0},
            "location": [3.0, 0.0, 0.0],
            "auto_uv": False,
        },
    ],
}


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
    tmp = tempfile.mkdtemp(prefix="blinder_texture_lightmap_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent(source).lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_presets_and_lightmap(blinder_bin: str) -> None:
    start = time.monotonic()
    out = tempfile.mkdtemp(prefix="blinder_texture_lightmap_out_")
    try:
        result = launch_script(
            blinder_bin,
            f"""
            import json
            import os
            import struct
            import blinder
            import bmesh
            import numpy as np
            from blinder.export import export_asset
            from blinder.scene_ir import compile_scene_ir
            from blinder.textures import _read_png, make_texture
            from blinder.uv_islands import overlapping_uv_faces, uv_quality

            OUT = {out!r}
            SCENE = json.loads({json.dumps(LIGHTMAP_SCENE)!r})

            def edges_match(path):
                image = _read_png(path)
                if image.ndim == 2:
                    image = image[:, :, None]
                if not np.array_equal(image[0], image[-1]):
                    raise AssertionError("top and bottom edges differ: " + path)
                if not np.array_equal(image[:, 0], image[:, -1]):
                    raise AssertionError("left and right edges differ: " + path)

            size = 48
            tiles_a = os.path.join(OUT, "tiles-a.png")
            tiles_b = os.path.join(OUT, "tiles-b.png")
            weave_a = os.path.join(OUT, "weave-a.png")
            weave_b = os.path.join(OUT, "weave-b.png")
            normal_path = os.path.join(OUT, "weave-normal.png")
            first = make_texture(tiles_a, kind="tiles", size=size, seed=4, tile_size=0.25, grout=0.08, variation=0.4)
            make_texture(tiles_b, kind="tiles", size=size, seed=4, tile_size=0.25, grout=0.08, variation=0.4)
            weave = make_texture(
                weave_a,
                kind="weave",
                size=size,
                seed=4,
                threads=6,
                thickness=0.5,
                normal=normal_path,
                strength=4,
            )
            make_texture(weave_b, kind="weave", size=size, seed=4, threads=6, thickness=0.5)
            if open(tiles_a, "rb").read() != open(tiles_b, "rb").read():
                raise AssertionError("tile seed was not stable")
            if open(weave_a, "rb").read() != open(weave_b, "rb").read():
                raise AssertionError("weave seed was not stable")
            edges_match(tiles_a)
            edges_match(weave_a)
            edges_match(normal_path)
            if first["kind"] != "tiles" or weave["normal"] != normal_path or weave["path"] != weave_a:
                raise AssertionError((first, weave))
            normal = _read_png(normal_path)
            if normal.shape[2] != 3:
                raise AssertionError(normal.shape)
            height = _read_png(weave_a)
            if height.ndim == 3:
                height = height.mean(axis=2)
            # Opposite borders duplicate the first sample. A slope falling
            # towards +V has a normal facing +V (green above neutral).
            height = height[:-1, :-1]
            up = np.roll(height, 1, axis=0)
            down = np.roll(height, -1, axis=0)
            left = np.roll(height, 1, axis=1)
            right = np.roll(height, -1, axis=1)
            dy = up - down
            slope = np.abs(dy) + np.abs(right - left)
            falling = np.unravel_index(int(np.argmin(dy)), dy.shape)
            flat = np.unravel_index(int(np.argmin(slope)), slope.shape)
            green = float(normal[falling][1])
            blue = float(normal[flat][2])
            if green <= 0.5:
                raise AssertionError(("green-up", green, falling))
            if blue <= 0.75:
                raise AssertionError(("flat blue", blue, flat))

            blinder.ops.wm.read_factory_settings(use_empty=True)
            left_cube = blinder.create_cube("Left", size=1.0)
            right_cube = blinder.create_cube("Right", size=1.0)
            right_cube.location = (3.0, 0.0, 0.0)
            blinder.api.uv_cube_project("Left")
            blinder.api.uv_cube_project("Right")

            def snapshot(obj):
                layer = obj.data.uv_layers["UVMap"]
                return [(round(float(loop.uv.x), 6), round(float(loop.uv.y), 6)) for loop in layer.data]

            before = {{"Left": snapshot(left_cube), "Right": snapshot(right_cube)}}
            packed = blinder.api.uv_lightmap(
                ["Left", "Right"],
                layer="Lightmap",
                margin=0.02,
                density=32,
                texture_size=256,
            )
            if packed["active"] != ["UVMap", "UVMap"]:
                raise AssertionError(packed["active"])
            after = {{"Left": snapshot(blinder.data.objects["Left"]), "Right": snapshot(blinder.data.objects["Right"])}}
            if before != after:
                raise AssertionError("UVMap changed")
            faces = []
            medians = []
            for name in ("Left", "Right"):
                obj = blinder.data.objects[name]
                layer = obj.data.uv_layers["Lightmap"]
                for poly in obj.data.polygons:
                    faces.append([(float(layer.data[i].uv.x), float(layer.data[i].uv.y)) for i in poly.loop_indices])
                bm = bmesh.new()
                bm.from_mesh(obj.data)
                uv_layer = bm.loops.layers.uv["Lightmap"]
                medians.append(uv_quality(bm, uv_layer, texture_size=256)["texel_density"]["median"])
                bm.free()
            overlaps = overlapping_uv_faces(faces)
            if overlaps != 0:
                raise AssertionError(("overlaps", overlaps))
            if any(abs(value - 32.0) / 32.0 > 0.05 for value in medians):
                raise AssertionError(medians)

            glb = os.path.join(OUT, "atlas.glb")
            usda = os.path.join(OUT, "atlas.usda")
            export_asset(glb, targets=["Left", "Right"], qa_enabled=False, auto_uv=False)
            export_asset(usda, profile="usd_ascii", targets=["Left", "Right"], qa_enabled=False, auto_uv=False)
            data = open(glb, "rb").read()
            payload_length = struct.unpack_from("<I", data, 12)[0]
            gltf = json.loads(data[20:20 + payload_length])
            texcoords = set()
            for mesh in gltf.get("meshes", []):
                for prim in mesh.get("primitives", []):
                    texcoords.update(prim.get("attributes", {{}}))
            usda_text = open(usda, encoding="utf-8").read()
            if "TEXCOORD_1" not in texcoords or "Lightmap" not in usda_text:
                raise AssertionError((sorted(texcoords), "Lightmap" in usda_text))

            blinder.ops.wm.read_factory_settings(use_empty=True)
            compiled = compile_scene_ir(SCENE)
            active = [blinder.data.objects[name].data.uv_layers.active.name for name in ("A", "B")]
            layers = [layer.name for name in ("A", "B") for layer in blinder.data.objects[name].data.uv_layers]
            if compiled["objects_created"] != ["A", "B"]:
                raise AssertionError(compiled["objects_created"])
            print({MARKER!r} + json.dumps({{
                "green": green,
                "blue": blue,
                "overlaps": overlaps,
                "medians": medians,
                "active": active,
                "layers": layers,
            }}))
            """,
        )
    finally:
        shutil.rmtree(out, ignore_errors=True)
    assert result["overlaps"] == 0, result
    assert result["green"] > 0.5 and result["blue"] > 0.75, result
    assert result["active"] == ["UVMap", "UVMap"], result
    assert result["layers"].count("Lightmap") == 2 and result["layers"].count("UVMap") == 2, result
    assert abs(result["medians"][0] - 32.0) / 32.0 <= 0.05, result
    elapsed = time.monotonic() - start
    print(
        f"[PASS] test_presets_and_lightmap ({elapsed:.3f}s): "
        f"tiles and weave tile, normal green {result['green']:.3f}, "
        f"lightmap median {result['medians'][0]:.2f}"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_presets_and_lightmap(args.blinder)


if __name__ == "__main__":
    main()
