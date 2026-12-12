#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""UDIM tiles 1001 and 1002 on the vase: USD keeps one <UDIM> path, glTF splits one material per tile.

Usage:
    python3 tests/blinder/udim_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from typing import Any


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MARKER = "BLINDER_UDIM_JSON:"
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
    tmp = tempfile.mkdtemp(prefix="blinder_udim_")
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


def test_udim(blinder_bin: str) -> None:
    start = time.monotonic()
    out = tempfile.mkdtemp(prefix="blinder_udim_out_")
    try:
        result = launch_script(
            blinder_bin,
            f"""
            import json
            import os
            import numpy as np
            import blinder
            from blinder.export import export_asset
            from blinder.textures import _write_png

            vase = {VASE!r}
            out = {out!r}
            token = os.path.join(out, "vase.<UDIM>.png")
            red = np.zeros((8, 8, 3), dtype=np.float64)
            blue = np.zeros((8, 8, 3), dtype=np.float64)
            red[:] = (0.85, 0.12, 0.1)
            blue[:] = (0.1, 0.25, 0.85)
            _write_png(os.path.join(out, "vase.1001.png"), red, depth=8)
            _write_png(os.path.join(out, "vase.1002.png"), blue, depth=8)

            blinder.clear_scene()
            blinder.import_asset(vase)
            meshes = [
                obj for obj in blinder.list_objects()
                if obj.type == "MESH" and len(obj.data.polygons) > 0
            ]
            if not meshes:
                raise AssertionError("vase import produced no mesh")
            obj = max(meshes, key=lambda item: len(item.data.polygons))
            if obj.data.uv_layers.active is None:
                blinder.uv_smart_project(obj)
            uv = obj.data.uv_layers.active.data
            for poly in obj.data.polygons:
                shift = 1.0 if poly.index % 2 else 0.0
                for loop_index in poly.loop_indices:
                    uv[loop_index].uv.x = (uv[loop_index].uv.x % 1.0) + shift

            compiled = blinder.compile_scene_ir(
                {{
                    "schema_version": "1.0",
                    "materials": {{
                        "VaseUDIM": {{
                            "pbr": {{
                                "roughness": 0.45,
                                "base_color_image": {{"path": token, "udim": [1001, 1002]}},
                            }}
                        }},
                        "VaseUDIMShared": {{
                            "pbr": {{
                                "roughness": 0.45,
                                "udim": [1001, 1002],
                                "base_color_image": token,
                            }}
                        }},
                    }},
                }},
                clear=False,
            )
            mat = blinder.data.materials["VaseUDIM"]
            shared = blinder.data.materials["VaseUDIMShared"]
            for material in (mat, shared):
                image = None
                for node in material.node_tree.nodes:
                    image = getattr(node, "image", None) or image
                if image is None or image.source != "TILED":
                    raise AssertionError(f"{{material.name}} did not load a tiled image")
                numbers = sorted(int(tile.number) for tile in image.tiles)
                if numbers != [1001, 1002]:
                    raise AssertionError(f"{{material.name}} tiles {{numbers}}")
                if image.packed_file is not None:
                    raise AssertionError(f"{{material.name}} UDIM image was packed")
                if "<UDIM>" not in image.filepath:
                    raise AssertionError(f"{{material.name}} filepath {{image.filepath!r}}")

            obj.data.materials.clear()
            obj.data.materials.append(mat)

            usd = export_asset(
                os.path.join(out, "vase.usda"),
                profile="usd_ascii",
                targets=[obj.name],
                qa_enabled=False,
                auto_uv=False,
            )
            usda_text = open(usd["filepath"], encoding="utf-8").read()
            if "<UDIM>" not in usda_text:
                raise AssertionError("USD export did not write a <UDIM> asset path")
            if usd.get("udim", {{}}).get("asset_path") != "<UDIM>":
                raise AssertionError(f"USD udim result {{usd.get('udim')}}")
            if usd["udim"]["tiles"] != [1001, 1002]:
                raise AssertionError(f"USD tiles {{usd['udim']['tiles']}}")
            import hashlib
            for number in (1001, 1002):
                copied = os.path.join(out, "textures", f"vase.{{number}}.png")
                source = os.path.join(out, f"vase.{{number}}.png")
                if not os.path.isfile(copied):
                    raise AssertionError(f"missing copied tile {{copied}}")
                if hashlib.sha256(open(copied, "rb").read()).digest() != hashlib.sha256(open(source, "rb").read()).digest():
                    raise AssertionError(f"copied tile {{number}} does not match the authored PNG")

            glb = export_asset(
                os.path.join(out, "vase.glb"),
                profile="gltf_glb",
                targets=[obj.name],
                qa_enabled=False,
                auto_uv=False,
            )
            if glb.get("udim", {{}}).get("gltf_fallback") != "one_material_per_tile":
                raise AssertionError(f"glTF udim result {{glb.get('udim')}}")
            if glb["material_count"] < 2:
                raise AssertionError(f"glTF material_count {{glb['material_count']}}")

            blinder.clear_scene()
            blinder.import_asset(usd["filepath"])
            tiled = [image for image in blinder.data.images if image.source == "TILED"]
            if not tiled:
                names = [(image.name, image.source, image.filepath) for image in blinder.data.images]
                raise AssertionError(f"USD reimport has no tiled image: {{names}}")
            re_numbers = sorted(int(tile.number) for tile in tiled[0].tiles)
            if re_numbers != [1001, 1002]:
                raise AssertionError(f"USD reimport tiles {{re_numbers}}")

            blinder.clear_scene()
            blinder.import_asset(glb["filepath"])
            imported_meshes = [
                item for item in blinder.list_objects()
                if item.type == "MESH" and item.data is not None
            ]
            slot_count = max((len(item.data.materials) for item in imported_meshes), default=0)
            if slot_count < 2:
                raise AssertionError(f"glTF reimport material slots {{slot_count}}")

            print({MARKER!r} + json.dumps({{
                "materials": compiled["materials_created"],
                "usd_udim": usd["udim"],
                "glb_udim": glb["udim"],
                "glb_material_count": glb["material_count"],
                "usd_reimport_tiles": re_numbers,
                "glb_reimport_slots": slot_count,
            }}))
            """,
        )
    finally:
        shutil.rmtree(out, ignore_errors=True)

    if result["usd_udim"]["asset_path"] != "<UDIM>":
        raise AssertionError(result)
    if result["glb_udim"]["gltf_fallback"] != "one_material_per_tile":
        raise AssertionError(result)
    if result["usd_reimport_tiles"] != [1001, 1002]:
        raise AssertionError(result)
    if result["glb_reimport_slots"] < 2:
        raise AssertionError(result)
    elapsed = time.monotonic() - start
    print(f"udim ok in {elapsed:.1f}s: {json.dumps(result)}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_udim(args.blinder)


if __name__ == "__main__":
    main()
