#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Copying a groom object must not segfault.

The duplicate used to keep the source hair node group. Evaluating both, or
removing the original, then walked that shared tree. The copy has to own its
group, keep a finite evaluated groom, and still evaluate after the original
is gone.

Usage:
    python3 tests/blinder/groom_copy_test.py /path/to/blinder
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


MARKER = "BLINDER_GROOM_COPY_JSON:"

INNER = r"""
import json
import math

import blinder
from blinder.api import duplicate
from blinder.groom import groom_on_surface

MARKER = "BLINDER_GROOM_COPY_JSON:"
COUNT = 16


def link(obj):
    collection = blinder.context.scene.collection
    if obj.name not in collection.objects:
        collection.objects.link(obj)
    return obj


def uv_quad():
    mesh = blinder.data.meshes.new("CopySurface")
    mesh.from_pydata(
        [(-1.0, -1.0, 0.0), (1.0, -1.0, 0.0), (1.0, 1.0, 0.0), (-1.0, 1.0, 0.0)],
        [],
        [(0, 1, 2, 3)],
    )
    mesh.uv_layers.new(name="UVMap")
    obj = blinder.data.objects.new("CopySurface", mesh)
    return link(obj)


def groom_modifier(obj):
    modifier = obj.modifiers.get("BlinderGroom")
    if modifier is None or modifier.type != "NODES" or modifier.node_group is None:
        raise RuntimeError(f"{obj.name} has no groom node group")
    return modifier


def evaluated_stats(obj):
    obj.update_tag()
    blinder.context.view_layer.update()
    data = obj.evaluated_get(blinder.context.evaluated_depsgraph_get()).data
    finite = 0
    raised = 0
    for curve in data.curves:
        root = curve.points[0].position
        tip = curve.points[-1].position
        coords = (root.x, root.y, root.z, tip.x, tip.y, tip.z)
        if all(math.isfinite(float(value)) for value in coords):
            finite += 1
        if float(tip.z) > float(root.z) + 1.0e-4:
            raised += 1
    return {"count": len(data.curves), "finite": finite, "raised": raised}


def main():
    blinder.ops.wm.read_factory_settings(use_empty=True)
    surface = uv_quad()
    created = groom_on_surface(surface.name, count=COUNT, points=4, length=0.02, groom_name="CopyGroom")
    original = blinder.data.objects[created["groom"]]
    original_group = groom_modifier(original).node_group.name
    before = evaluated_stats(original)
    if before["count"] < 1 or before["finite"] != before["count"] or before["raised"] < 1:
        raise RuntimeError(f"original groom did not evaluate: {before}")

    copied = duplicate(original, name="CopyGroomCopy")
    copied_group = groom_modifier(copied).node_group.name
    if copied_group == original_group:
        raise RuntimeError("copy still uses the original hair node group")
    after = evaluated_stats(copied)
    if after["count"] != before["count"] or after["finite"] != after["count"] or after["raised"] < 1:
        raise RuntimeError(f"copied groom did not evaluate: {after} original {before}")
    if copied.data.surface != surface:
        raise RuntimeError("copy lost its surface attachment")

    curves_copy = copied.data.copy()
    curves_object = blinder.data.objects.new("CopyCurvesOnly", curves_copy)
    link(curves_object)
    curves_only = evaluated_stats(curves_object)

    operator = "not-run"
    try:
        blinder.ops.object.select_all(action="DESELECT")
        copied.select_set(True)
        blinder.context.view_layer.objects.active = copied
        operator = str(blinder.ops.object.duplicate())
    except RuntimeError as exc:
        operator = f"error: {exc}"

    blinder.data.objects.remove(original, do_unlink=True)
    blinder.data.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    if groom_modifier(copied).node_group.name != copied_group:
        raise RuntimeError("removing the original replaced the copy's node group")
    survived = evaluated_stats(copied)
    if survived["count"] != after["count"] or survived["finite"] != survived["count"] or survived["raised"] < 1:
        raise RuntimeError(f"copy failed after the original was removed: {survived}")

    print(MARKER + json.dumps({
        "original_group": original_group,
        "copy_group": copied_group,
        "original_curves": before["count"],
        "copy_curves": after["count"],
        "copy_raised": after["raised"],
        "curves_only": curves_only["count"],
        "survived": survived["count"],
        "operator": operator,
        "material": created["material"],
        "surface": surface.name,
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
    tmp = tempfile.mkdtemp(prefix="blinder_groom_copy_")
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


def test_groom_copy(blinder_bin: str) -> None:
    ast.parse(textwrap.dedent(INNER).lstrip("\n"))
    result = launch_script(blinder_bin, INNER)
    assert result["original_curves"] == 16, result
    assert result["copy_curves"] == 16, result
    assert result["curves_only"] == 16, result
    assert result["survived"] == 16, result
    assert result["copy_raised"] >= 1, result
    assert result["copy_group"] != result["original_group"], result
    assert result["surface"] == "CopySurface", result
    assert isinstance(result["material"], str) and result["material"], result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    started = time.monotonic()
    test_groom_copy(args.blinder)
    elapsed = time.monotonic() - started
    print(f"groom_copy_test: ok ({elapsed:.1f}s)")


if __name__ == "__main__":
    main()
