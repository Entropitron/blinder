#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Render-still errors and the deprecation warnings Neo hit on scene load.

Usage:
    python3 tests/blinder/render_errors_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import textwrap


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [blinder_bin, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def extract_json_marker(stdout: str, marker: str = "BLINDER_RENDER_JSON:") -> dict:
    for line in stdout.splitlines():
        if line.startswith(marker):
            return json.loads(line[len(marker) :])
    raise AssertionError(f"Expected marker {marker!r} in stdout.\nSTDOUT:\n{stdout}")


def test_render_errors_and_deprecations(blinder_bin: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        out_png = os.path.join(tmp, "cube.png")
        missing_png = os.path.join(tmp, "missing.png")
        script_path = os.path.join(tmp, "render_errors.py")
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(
                textwrap.dedent(
                    f"""\
                    import json
                    import os
                    import warnings

                    import bmesh
                    import blinder
                    from mathutils import Vector

                    scene = blinder.context.scene
                    engine = scene.render.engine

                    mat = blinder.data.materials.new("WarnMat")
                    world = blinder.data.worlds.new("WarnWorld")
                    with warnings.catch_warnings(record=True) as caught:
                        warnings.simplefilter("always")
                        _ = mat.use_nodes
                        _ = world.use_nodes
                        _ = scene.compositing_node_group
                    warning_text = "\\n".join(str(item.message) for item in caught)

                    tree = blinder.data.node_groups.new("EmptyComp", "CompositorNodeTree")
                    for node in list(tree.nodes):
                        node.mute = True
                    try:
                        while len(tree.nodes) > 0:
                            tree.nodes.remove(tree.nodes[0])
                    except RuntimeError:
                        pass
                    scene.render.use_compositing = True
                    scene.compositing_node_group = tree
                    scene.render.image_settings.file_format = "PNG"
                    scene.render.filepath = {missing_png!r}
                    missing_error = ""
                    try:
                        blinder.ops.render.render(write_still=True)
                    except RuntimeError as exc:
                        missing_error = str(exc)

                    scene.render.use_compositing = False
                    png_bytes = 0
                    render_error = ""
                    if blinder.app.build_options.cycles:
                        mesh = blinder.data.meshes.new("CubeMesh")
                        bm = bmesh.new()
                        bmesh.ops.create_cube(bm, size=2.0)
                        bm.to_mesh(mesh)
                        bm.free()
                        cube = blinder.data.objects.new("Cube", mesh)
                        scene.collection.objects.link(cube)

                        cam_data = blinder.data.cameras.new("Cam")
                        cam = blinder.data.objects.new("Cam", cam_data)
                        cam.location = Vector((4.0, -4.0, 3.0))
                        direction = Vector((0.0, 0.0, 0.0)) - cam.location
                        cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
                        scene.collection.objects.link(cam)
                        scene.camera = cam

                        light_data = blinder.data.lights.new("Sun", type="SUN")
                        light_data.energy = 3.0
                        light = blinder.data.objects.new("Sun", light_data)
                        scene.collection.objects.link(light)

                        scene.render.engine = "CYCLES"
                        scene.cycles.device = "CPU"
                        scene.cycles.samples = 2
                        scene.cycles.use_denoising = False
                        scene.render.resolution_x = 16
                        scene.render.resolution_y = 16
                        scene.render.resolution_percentage = 100
                        scene.render.filepath = {out_png!r}
                        try:
                            blinder.ops.render.render(write_still=True)
                            png_bytes = os.path.getsize({out_png!r}) if os.path.isfile({out_png!r}) else 0
                        except RuntimeError as exc:
                            render_error = str(exc)

                    print(
                        "BLINDER_RENDER_JSON:"
                        + json.dumps(
                            {{
                                "engine": engine,
                                "warnings": warning_text,
                                "missing_error": missing_error,
                                "missing_exists": os.path.isfile({missing_png!r}),
                                "png_bytes": png_bytes,
                                "render_error": render_error,
                                "cycles": bool(blinder.app.build_options.cycles),
                            }}
                        )
                    )
                    """
                )
            )

        proc = run_blinder(blinder_bin, ["--python", script_path])
        assert proc.returncode == 0, (
            f"render error script failed ({proc.returncode}):\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
        combined = proc.stdout + "\n" + proc.stderr
        assert "Engine 'BLENDER_EEVEE' not available" not in combined, combined
        data = extract_json_marker(proc.stdout)

        assert data["engine"] == "CYCLES", data
        assert "Material.node_tree" in data["warnings"], data["warnings"]
        assert "World.node_tree" in data["warnings"], data["warnings"]
        assert "Scene.compositor_effects" in data["warnings"], data["warnings"]
        assert "Group Output" in data["missing_error"], data["missing_error"]
        assert data["missing_exists"] is False, data

        if data["cycles"]:
            assert data["render_error"] == "", data
            assert data["png_bytes"] > 0, data
            with open(out_png, "rb") as fh:
                assert fh.read(8) == b"\x89PNG\r\n\x1a\n"
        print(
            "[PASS] render_errors "
            f"engine={data['engine']} missing={data['missing_error'][:48]!r} "
            f"png_bytes={data['png_bytes']}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Render still errors and deprecation warnings.")
    parser.add_argument("blinder_bin", help="Path to the built blinder executable.")
    args = parser.parse_args()
    blinder_bin = os.path.abspath(args.blinder_bin)
    if not os.path.isfile(blinder_bin):
        print(f"Error: blinder executable not found: {blinder_bin}", file=sys.stderr)
        return 2
    test_render_errors_and_deprecations(blinder_bin)
    print("All render error tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
