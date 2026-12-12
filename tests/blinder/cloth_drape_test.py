#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Cloth drape baked to shape keys and USD blend-shape time samples.

A built cube and the teapot are the colliders. The cloth grid is built by
the tool. The last shape key must sit below the flat sheet, and the USDA
must carry time samples for the drape weights.

Usage:
    python3 tests/blinder/cloth_drape_test.py /path/to/blinder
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


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MARKER = "BLINDER_CLOTH_JSON:"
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
    tmp = tempfile.mkdtemp(prefix="blinder_cloth_")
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


def test_cloth_drape(blinder_bin: str) -> None:
    start = time.monotonic()
    out = tempfile.mkdtemp(prefix="blinder_cloth_out_")
    try:
        result = launch_script(
            blinder_bin,
            f"""
            import json
            import os
            import blinder
            from blinder.api import import_asset
            from blinder.cloth import cloth_drape
            from blinder.export import export_asset

            OUT = {out!r}

            def add_cube(name):
                verts = [
                    (-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
                    (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1),
                ]
                faces = [
                    (0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1),
                    (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0),
                ]
                mesh = blinder.data.meshes.new(name + "Mesh")
                mesh.from_pydata(verts, [], faces)
                mesh.update()
                obj = blinder.data.objects.new(name, mesh)
                blinder.context.scene.collection.objects.link(obj)
                return obj

            def measure(made):
                cloth = blinder.data.objects[made["cloth"]]
                keys = cloth.data.shape_keys.key_blocks
                basis_z = sum(item.co.z for item in keys["Basis"].data) / len(keys["Basis"].data)
                last_name = made["shape_keys"][-1]
                last_z = sum(item.co.z for item in keys[last_name].data) / len(keys[last_name].data)
                return {{
                    "cloth": made["cloth"],
                    "keys": made["shape_keys"],
                    "mean_travel": made["mean_travel"],
                    "basis_z": basis_z,
                    "last_z": last_z,
                    "frame_end": blinder.context.scene.frame_end,
                }}

            blinder.ops.wm.read_factory_settings(use_empty=True)
            add_cube("Block")
            cube = measure(cloth_drape("Block", frames=4, resolution=4))

            blinder.ops.wm.read_factory_settings(use_empty=True)
            imported = import_asset({TEAPOT!r})
            meshes = [obj for obj in imported if obj.type == "MESH" and len(obj.data.polygons)]
            surface = max(meshes, key=lambda obj: len(obj.data.polygons))
            teapot = cloth_drape(surface.name, frames=4, resolution=6)
            measured = measure(teapot)
            usda = export_asset(
                os.path.join(OUT, "teapot_cloth.usda"),
                profile="usd_ascii",
                targets=[teapot["cloth"]],
                qa_enabled=False,
                auto_uv=False,
                options={{"export_animation": True}},
            )
            text = open(usda["filepath"], encoding="utf-8").read()
            measured["usda_time_samples"] = "timeSamples" in text
            measured["usda_drape"] = "Drape_04" in text
            print({MARKER!r} + json.dumps({{"cube": cube, "teapot": measured}}))
            """,
        )
        for label in ("cube", "teapot"):
            info = result[label]
            assert info["keys"][0] == "Basis", info
            assert len(info["keys"]) == 5, info
            assert info["last_z"] < info["basis_z"] - 0.05, info
            assert info["mean_travel"] > 0.05, info
            assert info["frame_end"] == 4, info
        assert result["teapot"]["usda_time_samples"], result["teapot"]
        assert result["teapot"]["usda_drape"], result["teapot"]
    finally:
        shutil.rmtree(out, ignore_errors=True)
    elapsed = time.monotonic() - start
    print(
        f"[PASS] test_cloth_drape ({elapsed:.3f}s): "
        f"cube drop {result['cube']['basis_z'] - result['cube']['last_z']:.3f}, "
        f"teapot drop {result['teapot']['basis_z'] - result['teapot']['last_z']:.3f}"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_cloth_drape(args.blinder)


if __name__ == "__main__":
    main()
