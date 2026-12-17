#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""save_as_mainfile after a sculpt-mask edit while a groom is live.

A mask edit on a mesh that still has a hair groom used to segfault inside
the blend writer. Blinder does not persist that scene as a .blend, so the
operator returns an error. The same save still writes a file when no groom
exists, including after the mask edit.

Usage:
    python3 tests/blinder/groom_save_test.py /path/to/blinder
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


MARKER = "BLINDER_GROOM_SAVE_JSON:"

INNER = r"""
import json
import os
import tempfile

import blinder
from blinder.api import create_mesh
from blinder.groom import groom_on_surface

MARKER = "BLINDER_GROOM_SAVE_JSON:"

VERTS = [
    (-1.0, -1.0, -1.0),
    (1.0, -1.0, -1.0),
    (1.0, 1.0, -1.0),
    (-1.0, 1.0, -1.0),
    (-1.0, -1.0, 1.0),
    (1.0, -1.0, 1.0),
    (1.0, 1.0, 1.0),
    (-1.0, 1.0, 1.0),
]
FACES = [
    (0, 3, 2, 1),
    (4, 5, 6, 7),
    (0, 1, 5, 4),
    (3, 7, 6, 2),
    (0, 4, 7, 3),
    (1, 2, 6, 5),
]


def paint_mask(obj, weight):
    mesh = obj.data
    name = ".sculpt_mask_coat"
    attr = mesh.attributes.get(name)
    if attr is None:
        attr = mesh.attributes.new(name=name, type="FLOAT", domain="POINT")
    count = len(mesh.vertices)
    attr.data.foreach_set("value", [float(weight)] * count)
    mesh["blinder_sculpt_masks"] = json.dumps({"order": ["coat"]}, separators=(",", ":"))
    return count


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


def main():
    directory = tempfile.mkdtemp(prefix="blinder_groom_save_")
    surface = create_mesh("SaveCube", VERTS, FACES)
    plain = try_save(os.path.join(directory, "plain.blend"))
    mask_verts = paint_mask(surface, 0.25)
    masked = try_save(os.path.join(directory, "masked.blend"))
    groom = groom_on_surface(surface.name, count=4, points=3, length=0.05, fall=0.0, seed=2)
    mask_verts_live = paint_mask(surface, 0.75)
    refused = try_save(os.path.join(directory, "groom.blend"))
    payload = {
        "plain": plain,
        "masked": masked,
        "refused": refused,
        "mask_verts": mask_verts,
        "mask_verts_live": mask_verts_live,
        "groom": groom["groom"],
        "curves": len(blinder.data.hair_curves),
    }
    print(MARKER + json.dumps(payload))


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
    tmp = tempfile.mkdtemp(prefix="blinder_groom_save_")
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


def test_groom_save(blinder_bin: str) -> None:
    result = launch_script(blinder_bin, INNER)
    _saved(result["plain"])
    _saved(result["masked"])
    assert result["mask_verts"] == 8, result
    assert result["mask_verts_live"] == 8, result
    assert result["curves"] >= 1, result
    assert result["groom"], result
    refused = result["refused"]
    assert refused["raised"] is True, refused
    assert "does not save .blend files while hair grooms are in the scene" in refused["message"], refused
    assert refused["exists"] is False, refused


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    started = time.monotonic()
    test_groom_save(args.blinder)
    elapsed = time.monotonic() - started
    print(f"groom_save_test: ok ({elapsed:.1f}s)")


if __name__ == "__main__":
    main()
