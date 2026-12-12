#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Voronoi fracture of a built cube and the teapot.

Each run must produce more than one mesh. The cube pieces must sit on
opposite sides of the cut. USDA and GLB must name the teapot pieces.

Usage:
    python3 tests/blinder/fracture_test.py /path/to/blinder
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
MARKER = "BLINDER_FRACTURE_JSON:"
TEAPOT = os.path.join(REPO_ROOT, "tests", "scenes", "teapot", "Teapot.usd")


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 300) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_fracture_")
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


def test_fracture(blinder_bin: str) -> None:
    start = time.monotonic()
    out = tempfile.mkdtemp(prefix="blinder_fracture_out_")
    try:
        result = launch_script(
            blinder_bin,
            f"""
            import json
            import os
            import blinder
            from blinder.api import import_asset
            from blinder.export import export_asset
            from blinder.fracture import fracture_mesh

            OUT = {out!r}

            def cube():
                blinder.ops.wm.read_factory_settings(use_empty=True)
                verts = [
                    (-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
                    (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1),
                ]
                faces = [
                    (0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1),
                    (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0),
                ]
                mesh = blinder.data.meshes.new("CubeMesh")
                mesh.from_pydata(verts, [], faces)
                mesh.update()
                obj = blinder.data.objects.new("Cube", mesh)
                blinder.context.scene.collection.objects.link(obj)
                made = fracture_mesh("Cube", count=2, seed=1)
                centers = []
                for piece in made["pieces"]:
                    item = blinder.data.objects[piece["name"]]
                    count = len(item.data.vertices)
                    totals = [0.0, 0.0, 0.0]
                    for vert in item.data.vertices:
                        totals[0] += vert.co.x
                        totals[1] += vert.co.y
                        totals[2] += vert.co.z
                    centers.append([value / count for value in totals])
                return {{
                    "pieces": [piece["name"] for piece in made["pieces"]],
                    "faces": [piece["faces"] for piece in made["pieces"]],
                    "centers": centers,
                }}

            def teapot():
                blinder.ops.wm.read_factory_settings(use_empty=True)
                imported = import_asset({TEAPOT!r})
                meshes = [obj for obj in imported if obj.type == "MESH" and len(obj.data.polygons)]
                surface = max(meshes, key=lambda obj: len(obj.data.polygons))
                made = fracture_mesh(surface.name, count=4, seed=1)
                names = [piece["name"] for piece in made["pieces"]]
                usda = export_asset(
                    os.path.join(OUT, "teapot.usda"),
                    profile="usd_ascii",
                    targets=names,
                    qa_enabled=False,
                    auto_uv=False,
                )
                text = open(usda["filepath"], encoding="utf-8").read()
                glb = export_asset(
                    os.path.join(OUT, "teapot.glb"),
                    profile="gltf_glb",
                    targets=names,
                    qa_enabled=False,
                    auto_uv=False,
                )
                return {{
                    "pieces": names,
                    "usda_hits": [name for name in names if name in text],
                    "glb": glb["filepath"],
                }}

            print({MARKER!r} + json.dumps({{"cube": cube(), "teapot": teapot()}}))
            """,
        )
        cube = result["cube"]
        assert len(cube["pieces"]) > 1, cube
        assert all(faces > 0 for faces in cube["faces"]), cube
        a, b = cube["centers"][0], cube["centers"][1]
        separation = sum((a[i] - b[i]) ** 2 for i in range(3)) ** 0.5
        assert separation > 0.2, cube
        teapot = result["teapot"]
        assert len(teapot["pieces"]) > 1, teapot
        assert teapot["usda_hits"] == teapot["pieces"], teapot
        document = glb_json(teapot["glb"])
        node_names = [node.get("name") for node in document.get("nodes") or []]
        missing = [name for name in teapot["pieces"] if name not in node_names]
        assert not missing, {"missing": missing, "nodes": node_names}
    finally:
        shutil.rmtree(out, ignore_errors=True)
    elapsed = time.monotonic() - start
    print(
        f"[PASS] test_fracture ({elapsed:.3f}s): "
        f"cube {len(result['cube']['pieces'])} pieces, "
        f"teapot {len(result['teapot']['pieces'])} pieces"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_fracture(args.blinder)


if __name__ == "__main__":
    main()
