#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Cycles renders a known OpenVDB density grid, and an empty scene stays empty.

    python3 tests/blinder/cycles_volume_grid_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path


SCRIPT = textwrap.dedent(
    """
    from pathlib import Path

    import blinder
    import numpy as np
    from mathutils import Vector

    vdb_path = Path(VDB_PATH)
    out_volume = Path(OUT_VOLUME)
    out_empty = Path(OUT_EMPTY)

    def render(path, with_volume):
        blinder.ops.wm.read_factory_settings(use_empty=True)
        scene = blinder.context.scene
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 8
        scene.cycles.use_denoising = False
        scene.render.resolution_x = 32
        scene.render.resolution_y = 32
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "PNG"
        scene.render.filepath = str(path)
        scene.view_settings.view_transform = "Standard"

        cam_data = blinder.data.cameras.new("Cam")
        cam = blinder.data.objects.new("Cam", cam_data)
        target = Vector((1.0, 1.0, 1.0))
        cam.location = Vector((1.0, -2.4, 1.0))
        cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(cam)
        scene.camera = cam

        light_data = blinder.data.lights.new("Sun", type="SUN")
        light_data.energy = 4.0
        light = blinder.data.objects.new("Sun", light_data)
        light.rotation_euler = (0.6, 0.2, 0.4)
        scene.collection.objects.link(light)

        if with_volume:
            volume = blinder.data.volumes.new("DensityBlock")
            volume.filepath = str(vdb_path)
            obj = blinder.data.objects.new("DensityBlock", volume)
            scene.collection.objects.link(obj)
            material = blinder.data.materials.new("DensityBlock")
            nodes = material.node_tree.nodes
            links = material.node_tree.links
            nodes.clear()
            output = nodes.new("ShaderNodeOutputMaterial")
            principled = nodes.new("ShaderNodeVolumePrincipled")
            info = nodes.new("ShaderNodeVolumeInfo")
            principled.inputs["Density"].default_value = 0.0
            links.new(info.outputs["Density"], principled.inputs["Density"])
            links.new(principled.outputs["Volume"], output.inputs["Volume"])
            obj.data.materials.append(material)

        blinder.ops.render.render(write_still=True)
        image = blinder.data.images.load(str(path))
        pixels = np.array(image.pixels[:], dtype=np.float32).reshape(32, 32, 4)
        blinder.data.images.remove(image)
        return pixels

    volume_pixels = render(out_volume, True)
    empty_pixels = render(out_empty, False)
    volume_luma = volume_pixels[:, :, :3].mean(axis=2)
    empty_luma = empty_pixels[:, :, :3].mean(axis=2)
    center = float(volume_luma[12:20, 12:20].mean())
    corner = float(volume_luma[:4, :4].mean())
    empty_mean = float(empty_luma.mean())
    assert center > 0.05, center
    assert center > corner + 0.03, (center, corner)
    assert empty_mean < 0.02, empty_mean
    assert center > empty_mean + 0.04, (center, empty_mean)
    print(
        "cycles_volume_grid_test: volume center "
        f"{center:.4f} corner {corner:.4f} empty {empty_mean:.4f}"
    )
    """
)


WRITE_GRID = textwrap.dedent(
    """
    import openvdb
    grid = openvdb.FloatGrid()
    grid.name = "density"
    grid.transform = openvdb.createLinearTransform(voxelSize=0.125)
    grid.fill((4, 4, 4), (11, 11, 11), 1.0)
    openvdb.write(VDB_PATH, grid)
    print("wrote", VDB_PATH)
    """
)


def _write_grid(binary: str, vdb_path: Path) -> None:
    fixture = Path(__file__).resolve().parent / "density_block.vdb"
    proc = subprocess.run(
        [
            binary,
            "--background",
            "--factory-startup",
            "--python-expr",
            "VDB_PATH = " + repr(str(vdb_path)) + "\n" + WRITE_GRID,
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode == 0 and vdb_path.is_file() and vdb_path.stat().st_size > 0:
        return
    if not fixture.is_file():
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit("cycles_volume_grid_test could not write the density grid")
    shutil.copyfile(fixture, vdb_path)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("BLINDER_BIN", "")
    if not binary:
        print("cycles_volume_grid_test needs a Blinder binary", file=sys.stderr)
        return 2

    work = Path(os.environ.get("TMPDIR", "/tmp")) / "blinder_cycles_volume_grid"
    work.mkdir(parents=True, exist_ok=True)
    vdb_path = work / "density_block.vdb"
    if vdb_path.exists():
        vdb_path.unlink()
    _write_grid(binary, vdb_path)

    script = (
        "VDB_PATH = "
        + repr(str(vdb_path))
        + "\nOUT_VOLUME = "
        + repr(str(work / "volume.png"))
        + "\nOUT_EMPTY = "
        + repr(str(work / "empty.png"))
        + "\n"
        + SCRIPT
    )
    proc = subprocess.run(
        [binary, "--background", "--factory-startup", "--python-expr", script],
        check=False,
        capture_output=True,
        text=True,
    )
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    if proc.returncode != 0 or "cycles_volume_grid_test:" not in proc.stdout:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
