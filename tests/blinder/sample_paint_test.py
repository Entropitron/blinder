#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sample a painted swatch written by the test into base color and flake coat.

Usage:
    python3 tests/blinder/sample_paint_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
from typing import Any


MARKER = "BLINDER_PAINT_JSON:"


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


def test_sample_paint(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_paint_")
    try:
        script_path = os.path.join(tmp, "script.py")
        source = textwrap.dedent(
            f"""
            import json
            import os
            import numpy as np
            import blinder
            from blinder.paint import _load_rgba
            from blinder.textures import _write_png

            photo = os.path.join({tmp!r}, "candy.png")
            flat_path = os.path.join({tmp!r}, "flat.png")
            candy = np.zeros((24, 24, 3), dtype=np.float64)
            candy[:, :] = (0.75, 0.08, 0.06)
            candy[0, :8] = (0.95, 0.82, 0.35)
            flat = np.full((16, 16, 3), 0.42, dtype=np.float64)
            _write_png(photo, candy, depth=8)
            _write_png(flat_path, flat, depth=8)
            loaded = _load_rgba(photo)
            # _write_png stores numpy row 0 as the top of the PNG. After the
            # bottom-first Blinder load is flipped, that gold stripe stays on top.
            top_gold = loaded[0, :8, :3]
            bottom_body = loaded[-1, :, :3]

            blinder.clear_scene()
            blinder.create_cube("Swatch", size=0.2)
            paint = blinder.sample_paint(photo, material="Candy", target="Swatch")
            mat = blinder.data.materials[paint["material"]]
            bsdf = next(node for node in mat.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
            base = [round(float(c), 6) for c in bsdf.inputs["Base Color"].default_value[:3]]
            flake = [round(float(c), 6) for c in bsdf.inputs["Coat Tint"].default_value[:3]]
            plain = blinder.sample_paint(flat_path, material="Flat")
            print({MARKER!r} + json.dumps({{
                "base": base,
                "flake": flake,
                "coat": paint["coat"],
                "metallic": paint["metallic"],
                "slot": blinder.get_object("Swatch").data.materials[0].name,
                "flat_coat": plain["coat"],
                "flat_base": plain["base_color"][:3],
                "flat_flake": plain["flake_color"][:3],
                "top_gold": [round(float(c), 5) for c in top_gold.mean(axis=0)],
                "bottom_body": [round(float(c), 5) for c in bottom_body.mean(axis=0)],
            }}))
            """
        )
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(source.lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path])
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        data = extract_json_marker(proc.stdout)
        base = data["base"]
        flake = data["flake"]
        assert base[0] > base[1] * 2 and base[0] > base[2] * 2, data
        assert flake[0] > flake[2] and flake[1] > flake[2] and flake[1] > base[1], data
        assert data["coat"] > 0.1, data
        assert data["slot"] == "Candy", data
        assert data["flat_coat"] == 0.0, data
        for channel in range(3):
            assert abs(data["flat_base"][channel] - data["flat_flake"][channel]) < 1e-5, data
        assert data["top_gold"][1] > data["bottom_body"][1], data
        assert data["bottom_body"][0] > data["bottom_body"][1] * 2, data
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the paint sampling test.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_sample_paint(args.blinder_bin)
    print("[PASS] sample_paint_test")


if __name__ == "__main__":
    main()
