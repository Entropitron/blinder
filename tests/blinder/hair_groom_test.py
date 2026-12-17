#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Curve groom and hair cards on a built cube, the vase, and the teapot.

USD ASCII must contain BasisCurves. The GLB must contain the card mesh and the
strand atlas, and the export report must say the groom curves were omitted.
One low-sample CPU render of the vase cards must not be empty.

Usage:
    python3 tests/blinder/hair_groom_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import subprocess
import tempfile
import textwrap
import time
from typing import Any


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MARKER = "BLINDER_HAIR_JSON:"
TEAPOT = os.path.join(REPO_ROOT, "tests", "scenes", "teapot", "Teapot.usd")
VASE = os.path.join(
    REPO_ROOT,
    "tests",
    "scenes",
    "antique_ceramic_vase_01",
    "antique_ceramic_vase_01_1k.usdc",
)


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 900) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 900) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_hair_")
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


def glb_json(path: str) -> dict[str, Any]:
    with open(path, "rb") as fh:
        data = fh.read()
    length = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20 : 20 + length])


def test_hair(blinder_bin: str) -> None:
    start = time.monotonic()
    out = tempfile.mkdtemp(prefix="blinder_hair_out_")
    try:
        result = launch_script(
            blinder_bin,
            f"""
            import json
            import os
            import blinder
            from blinder.api import create_mesh, import_asset
            from blinder.export import export_asset
            from blinder.groom import groom_on_surface, hair_cards
            from blinder.render import render_view

            OUT = {out!r}

            def positions(obj):
                return [tuple(round(c, 5) for c in p.position) for p in obj.data.points]

            def largest_mesh(imported):
                meshes = [obj for obj in imported if obj.type == "MESH" and obj.data is not None]
                return max(meshes, key=lambda obj: len(obj.data.polygons))

            def grow(surface, tag):
                span = max(float(v) for v in surface.dimensions)
                length = max(span * 0.12, 0.02)
                groom = groom_on_surface(
                    surface.name, count=12, length=length, seed=7, points=4, groom_name=tag + "_groom"
                )
                cards = hair_cards(
                    groom["groom"],
                    width=max(length * 0.08, 0.002),
                    atlas_path=os.path.join(OUT, tag + "_atlas.png"),
                    card_name=tag + "_cards",
                )
                usda = export_asset(
                    os.path.join(OUT, tag + ".usda"),
                    profile="usd_ascii",
                    targets=[groom["groom"]],
                    qa_enabled=False,
                    auto_uv=False,
                )
                text = open(usda["filepath"], encoding="utf-8").read()
                glb = export_asset(
                    os.path.join(OUT, tag + ".glb"),
                    profile="gltf_glb",
                    targets=[groom["groom"], cards["cards"]],
                    qa_enabled=False,
                    auto_uv=False,
                )
                return {{
                    "groom": groom,
                    "cards": cards,
                    "usda_basis": "BasisCurves" in text,
                    "usda_curves": text.count("def BasisCurves"),
                    "warnings": glb["warnings"],
                    "glb": glb["filepath"],
                    "points": len(positions(blinder.data.objects[groom["groom"]])),
                }}

            blinder.ops.wm.read_factory_settings(use_empty=True)
            cube = create_mesh(
                "HairCube",
                [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
                 (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)],
                [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)],
            )
            first = groom_on_surface(cube.name, count=6, length=0.3, seed=3, points=4, groom_name="SeedA")
            first_pos = positions(blinder.data.objects[first["groom"]])
            blinder.data.objects.remove(blinder.data.objects[first["groom"]])
            second = groom_on_surface(cube.name, count=6, length=0.3, seed=3, points=4, groom_name="SeedB")
            same_seed = positions(blinder.data.objects[second["groom"]]) == first_pos
            other = groom_on_surface(cube.name, count=6, length=0.3, seed=4, points=4, groom_name="SeedC")
            different_seed = positions(blinder.data.objects[other["groom"]]) != first_pos

            cube_info = grow(cube, "cube")
            blinder.ops.wm.read_factory_settings(use_empty=True)
            vase = largest_mesh(import_asset({VASE!r}))
            vase_info = grow(vase, "vase")
            for obj in list(blinder.data.objects):
                if obj.type == "MESH" and obj.name != vase_info["cards"]["cards"]:
                    obj.hide_render = True
                # The groom now renders with Principled Hair, which is dark and
                # sits on the cards. This frame is the card albedo, not the strands.
                if obj.type == "CURVES":
                    obj.hide_render = True
            png = os.path.join(OUT, "vase_cards.png")
            render_view(
                png,
                targets=[vase_info["cards"]["cards"]],
                resolution=(64, 64),
                samples=4,
                device="CPU",
                auto_light=True,
            )
            image = blinder.data.images.load(png)
            bright = 0
            pixels = image.pixels
            for index in range(0, len(pixels), 4):
                # Background is about 0.08. The ribbons are thin at 64x64, so only
                # a handful of pixels clear 0.25. The old floor of 16 was the
                # default-white strands, which this frame no longer includes.
                if (pixels[index] + pixels[index + 1] + pixels[index + 2]) / 3.0 > 0.25:
                    bright += 1

            blinder.ops.wm.read_factory_settings(use_empty=True)
            teapot = largest_mesh(import_asset({TEAPOT!r}))
            teapot_info = grow(teapot, "teapot")

            print({MARKER!r} + json.dumps({{
                "same_seed": same_seed,
                "different_seed": different_seed,
                "cube": cube_info,
                "vase": vase_info,
                "teapot": teapot_info,
                "bright": bright,
                "png_bytes": os.path.getsize(png),
            }}))
            """,
        )
        assert result["same_seed"] and result["different_seed"], result
        for label in ("cube", "vase", "teapot"):
            info = result[label]
            assert info["usda_basis"] and info["usda_curves"] >= 1, info
            assert info["groom"]["curves"] == 12 and info["points"] == 48, info
            assert info["cards"]["faces"] == 36, info
            assert any("omitted groom curves" in warning for warning in info["warnings"]), info
            document = glb_json(info["glb"])
            assert document.get("meshes"), document
            images = document.get("images") or []
            assert images and all(image.get("mimeType") == "image/png" for image in images), images
        assert 4 <= result["bright"] < 64 * 64 and result["png_bytes"] > 100, result
    finally:
        shutil.rmtree(out, ignore_errors=True)

    elapsed = time.monotonic() - start
    print(
        f"[PASS] test_hair ({elapsed:.3f}s): "
        f"12 strands on cube, vase, and teapot; USDA BasisCurves; "
        f"GLB cards plus atlas; {result['bright']} bright render pixels"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_hair(args.blinder)


if __name__ == "__main__":
    main()
