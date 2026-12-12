#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Still-image compositor: Render Layers into Glare, and the node denylist.

The teapot is the subject. A Cycles still with the glare effect must differ
from the same still with compositing off. Movie clip, tracking, sequencer,
and time nodes stay unregistered.

Usage:
    python3 tests/blinder/compositor_stills_test.py /path/to/blinder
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


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MARKER = "BLINDER_COMPOSITOR_JSON:"
TEAPOT = os.path.join(REPO_ROOT, "tests", "scenes", "teapot", "Teapot.usd")
DROPPED = (
    "CompositorNodeKeyingScreen",
    "CompositorNodeMovieClip",
    "CompositorNodeMovieDistortion",
    "CompositorNodePlaneTrackDeform",
    "CompositorNodeSceneTime",
    "CompositorNodeSequencerStripInfo",
    "CompositorNodeStabilize",
    "CompositorNodeTime",
    "CompositorNodeTrackPos",
)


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


def png_signature(path: str) -> bool:
    with open(path, "rb") as handle:
        return handle.read(8) == b"\x89PNG\r\n\x1a\n"


def test_compositor_stills(blinder_bin: str) -> None:
    out = tempfile.mkdtemp(prefix="blinder_comp_out_")
    tmp = tempfile.mkdtemp(prefix="blinder_comp_")
    try:
        script_path = os.path.join(tmp, "script.py")
        source = textwrap.dedent(
            """
            import json
            import os
            import blinder
            from blinder.api import import_asset
            from mathutils import Vector

            OUT = __OUT__
            imported = import_asset(__TEAPOT__)
            meshes = [obj for obj in imported if obj.type == "MESH"]
            if not meshes:
                raise RuntimeError("teapot import produced no mesh")
            teapot = meshes[0]

            mat = blinder.data.materials.new("TeapotEmit")
            mat.use_nodes = True
            bsdf = next(node for node in mat.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
            bsdf.inputs["Emission Color"].default_value = (1.0, 0.85, 0.4, 1.0)
            bsdf.inputs["Emission Strength"].default_value = 8.0
            if teapot.data.materials:
                teapot.data.materials[0] = mat
            else:
                teapot.data.materials.append(mat)

            scene = blinder.context.scene
            if scene.world is None:
                scene.world = blinder.data.worlds.new("Dark")
            scene.world.use_nodes = True
            background = next(node for node in scene.world.node_tree.nodes if node.type == "BACKGROUND")
            background.inputs["Strength"].default_value = 0.0

            cam_data = blinder.data.cameras.new("Cam")
            cam = blinder.data.objects.new("Cam", cam_data)
            cam.location = Vector((2.2, -2.4, 1.4))
            cam.rotation_euler = (Vector((0.0, 0.0, 0.4)) - cam.location).to_track_quat("-Z", "Y").to_euler()
            scene.collection.objects.link(cam)
            scene.camera = cam

            light_data = blinder.data.lights.new("Key", type="POINT")
            light_data.energy = 50.0
            light = blinder.data.objects.new("Key", light_data)
            light.location = Vector((1.2, -1.0, 1.6))
            scene.collection.objects.link(light)

            tree = blinder.data.node_groups.new("TeapotGlare", "CompositorNodeTree")
            tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
            layers = tree.nodes.new("CompositorNodeRLayers")
            glare = tree.nodes.new("CompositorNodeGlare")
            glare.inputs["Threshold"].default_value = 0.2
            glare.inputs["Strength"].default_value = 1.0
            group_out = tree.nodes.new("NodeGroupOutput")
            tree.links.new(layers.outputs["Image"], glare.inputs["Image"])
            tree.links.new(glare.outputs["Image"], group_out.inputs["Image"])

            effect = scene.compositor_effects.new("Glare")
            effect.node_group = tree
            scene.render.use_compositing = True

            scene.render.compositor_device = "CPU"
            scene.render.engine = "CYCLES"
            scene.cycles.device = "CPU"
            scene.cycles.samples = 4
            scene.cycles.use_denoising = False
            scene.render.resolution_x = 32
            scene.render.resolution_y = 32
            scene.render.resolution_percentage = 100

            glare_path = os.path.join(OUT, "glare.png")
            plain_path = os.path.join(OUT, "plain.png")
            scene.render.filepath = glare_path
            blinder.ops.render.render(write_still=True)
            scene.render.use_compositing = False
            scene.render.filepath = plain_path
            blinder.ops.render.render(write_still=True)

            registered = sorted(
                name for name in dir(blinder.types) if name.startswith("CompositorNode")
            )
            print(__MARKER__ + json.dumps({
                "glare": glare_path,
                "plain": plain_path,
                "glare_bytes": os.path.getsize(glare_path),
                "plain_bytes": os.path.getsize(plain_path),
                "registered": registered,
                "alias": hasattr(scene, "compositing_node_group"),
            }))
            """
        )
        source = (
            source.replace("__OUT__", repr(out))
            .replace("__TEAPOT__", repr(TEAPOT))
            .replace("__MARKER__", repr(MARKER))
        )
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(source.lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path])
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        data = extract_json_marker(proc.stdout)
        assert png_signature(data["glare"]), data
        assert png_signature(data["plain"]), data
        assert data["glare_bytes"] > 32 and data["plain_bytes"] > 32, data
        glare_bytes = open(data["glare"], "rb").read()
        plain_bytes = open(data["plain"], "rb").read()
        assert glare_bytes != plain_bytes, "Glare still matched the uncomposited still"
        registered = set(data["registered"])
        assert "CompositorNodeRLayers" in registered, data["registered"]
        assert "CompositorNodeGlare" in registered, data["registered"]
        present_dropped = sorted(registered.intersection(DROPPED))
        assert not present_dropped, present_dropped
        assert data["alias"] is True, data
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(out, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the still-image compositor teapot test.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_compositor_stills(args.blinder_bin)
    print("[PASS] compositor_stills_test")


if __name__ == "__main__":
    main()
