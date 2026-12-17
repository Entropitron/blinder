#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A groom must survive more than three Cycles frames in one process.

Sharing the curves' float3 positions with Cycles left no padding after the
last key. A 16-byte load of that key walks off the allocation and corrupts
the heap, so the fault shows up a few frames later rather than on frame 1.
One animation render of four frames keeps a single render engine. Four stills
after that are the turntable path, still in the same process.

Usage:
    python3 tests/blinder/groom_cycles_frames_test.py /path/to/blinder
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


MARKER = "BLINDER_GROOM_CYCLES_FRAMES_JSON:"
FRAMES = 4

INNER = r"""
import json
import os
import shutil
import tempfile

import blinder
from blinder.groom import groom_on_surface
from mathutils import Vector

MARKER = "BLINDER_GROOM_CYCLES_FRAMES_JSON:"
FRAMES = 4


def link(obj):
    collection = blinder.context.scene.collection
    if obj.name not in collection.objects:
        collection.objects.link(obj)
    return obj


def png_sizes(directory, names):
    sizes = {}
    for name in names:
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            raise RuntimeError(f"missing render {name!r} in {sorted(os.listdir(directory))}")
        sizes[name] = os.path.getsize(path)
        if sizes[name] <= 0:
            raise RuntimeError(f"empty render {name}")
    return sizes


def main():
    if not blinder.app.build_options.cycles:
        print(MARKER + json.dumps({"skipped": True}))
        return

    out = tempfile.mkdtemp(prefix="blinder_groom_cycles_frames_")
    try:
        mesh = blinder.data.meshes.new("FrameSurface")
        mesh.from_pydata(
            [(-1.0, -1.0, 0.0), (1.0, -1.0, 0.0), (1.0, 1.0, 0.0), (-1.0, 1.0, 0.0)],
            [],
            [(0, 1, 2, 3)],
        )
        surface = blinder.data.objects.new("FrameSurface", mesh)
        link(surface)
        groom = groom_on_surface(
            surface.name,
            count=256,
            points=8,
            length=0.05,
            seed=1,
            groom_name="FrameGroom",
        )

        scene = blinder.context.scene
        cam_data = blinder.data.cameras.new("FrameCam")
        cam = blinder.data.objects.new("FrameCam", cam_data)
        cam.location = Vector((0.0, -3.0, 1.2))
        cam.rotation_euler = (Vector((0.0, 0.0, 0.2)) - cam.location).to_track_quat("-Z", "Y").to_euler()
        link(cam)
        scene.camera = cam

        sun_data = blinder.data.lights.new("FrameSun", type="SUN")
        sun_data.energy = 3.0
        sun = blinder.data.objects.new("FrameSun", sun_data)
        sun.location = Vector((1.0, -1.0, 3.0))
        link(sun)

        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 1
        scene.cycles.use_denoising = False
        scene.render.resolution_x = 16
        scene.render.resolution_y = 16
        scene.render.resolution_percentage = 100
        scene.render.use_persistent_data = False
        scene.render.use_motion_blur = False
        scene.render.image_settings.file_format = "PNG"
        scene.frame_start = 1
        scene.frame_end = FRAMES
        scene.frame_set(1)

        scene.render.filepath = os.path.join(out, "anim_")
        blinder.ops.render.render(animation=True)
        anim_names = sorted(
            name for name in os.listdir(out) if name.startswith("anim_") and name.endswith(".png")
        )
        if len(anim_names) != FRAMES:
            raise RuntimeError(f"expected {FRAMES} animation frames, found {anim_names}")
        anim_sizes = png_sizes(out, anim_names)

        still_names = []
        for frame in range(1, FRAMES + 1):
            scene.frame_set(frame)
            name = f"still_{frame}.png"
            still_names.append(name)
            scene.render.filepath = os.path.join(out, name)
            blinder.ops.render.render(write_still=True)
        still_sizes = png_sizes(out, still_names)

        print(MARKER + json.dumps({
            "skipped": False,
            "groom": groom["groom"],
            "material": groom["material"],
            "curves": groom["curves"],
            "animation_frames": len(anim_names),
            "still_frames": len(still_names),
            "animation_bytes": sum(anim_sizes.values()),
            "still_bytes": sum(still_sizes.values()),
        }))
    finally:
        shutil.rmtree(out, ignore_errors=True)


main()
"""


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 240) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 240) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_groom_cycles_frames_")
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


def test_cycles_frames(blinder_bin: str) -> None:
    ast.parse(textwrap.dedent(INNER).lstrip("\n"))
    result = launch_script(blinder_bin, INNER)
    if result.get("skipped"):
        print("[SKIP] groom_cycles_frames (built with WITH_CYCLES=OFF)")
        return
    assert result["animation_frames"] == FRAMES, result
    assert result["still_frames"] == FRAMES, result
    assert result["animation_bytes"] > 0, result
    assert result["still_bytes"] > 0, result
    assert result["curves"] == 256, result
    assert isinstance(result["material"], str) and result["material"], result
    assert result["groom"] == "FrameGroom", result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    started = time.monotonic()
    test_cycles_frames(args.blinder)
    elapsed = time.monotonic() - started
    print(f"groom_cycles_frames_test: ok ({elapsed:.1f}s)")


if __name__ == "__main__":
    main()
