#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""blinder_ref_maps: gradient colour, stripe direction, and a groom dry-run.

The fixture is an unlit attribute render. The colour sphere is 16 by 8
segments at 128 px from 4 cameras, one sample. The stripe plane is a 16 by 16
grid at 128 px from one camera. Those sizes are in the JSON marker.

Usage:
    python3 tests/blinder/ref_maps_test.py /path/to/blinder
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


MARKER = "BLINDER_REF_MAPS_JSON:"

# The Blender script. __OUT__ and __MARKER__ are replaced before it runs.
_SCRIPT = """
    import json
    import math
    import os

    import blinder
    import numpy as np
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector

    from blinder.api import create_camera, create_grid, create_uv_sphere
    from blinder.meshtools.refmaps import project_world, ref_maps
    from blinder.production import TOOLS
    from blinder.render import render_view

    OUT = __OUT__
    MARKER = __MARKER__
    RESOLUTION = 128
    SPHERE_SEGMENTS = 16
    SPHERE_RINGS = 8
    GRID_SEGMENTS = 16
    STRIPE_CYCLES = 3
    COLOR_VIEWS = 4

    assert "blinder_ref_maps" in TOOLS, sorted(TOOLS)
    assert "blinder_retopo" in TOOLS, sorted(TOOLS)
    assert "blinder_uv_pipeline" in TOOLS, sorted(TOOLS)
    assert TOOLS["blinder_ref_maps"].method == "meshtools.ref_maps"
    assert TOOLS["blinder_retopo"].method == "meshtools.retopo"
    assert TOOLS["blinder_uv_pipeline"].method == "meshtools.uv_pipeline"

    blinder.ops.wm.read_factory_settings(use_empty=True)

    def local_positions(obj):
        mesh = obj.data
        coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", coords)
        return coords.reshape(-1, 3).astype(np.float64)

    def paint_color(obj, rgb):
        mesh = obj.data
        existing = mesh.color_attributes.get("src_color")
        if existing is not None:
            mesh.color_attributes.remove(existing)
        attr = mesh.color_attributes.new(name="src_color", type="FLOAT_COLOR", domain="POINT")
        packed = np.ones((len(rgb), 4), dtype=np.float32)
        packed[:, :3] = np.clip(rgb, 0.0, 1.0).astype(np.float32)
        attr.data.foreach_set("color", np.ascontiguousarray(packed).ravel())
        mesh.update()

    def read_color(mesh, name):
        attr = mesh.attributes.get(name)
        assert attr is not None, name
        data = np.empty(len(mesh.vertices) * 4, dtype=np.float32)
        attr.data.foreach_get("color", data)
        return data.reshape(-1, 4)[:, :3].astype(np.float64)

    def read_float(mesh, name):
        attr = mesh.attributes.get(name)
        assert attr is not None, name
        data = np.empty(len(mesh.vertices), dtype=np.float32)
        attr.data.foreach_get("value", data)
        return data.astype(np.float64)

    def read_vector(mesh, name):
        attr = mesh.attributes.get(name)
        assert attr is not None, name
        data = np.empty((len(mesh.vertices), 3), dtype=np.float32)
        attr.data.foreach_get("vector", data.ravel())
        return data.astype(np.float64)

    def srgb_levels(rgb):
        color = np.clip(rgb, 0.0, 1.0)
        encoded = np.where(
            color <= 0.0031308,
            color * 12.92,
            1.055 * np.power(color, 1.0 / 2.4) - 0.055,
        )
        return np.rint(np.clip(encoded, 0.0, 1.0) * 255.0)

    def make_camera(name, location, *, look, rotation):
        camera = create_camera(
            name,
            location=location,
            rotation=rotation,
            look_at_point=look,
            lens=50.0,
            clip_start=0.01,
            clip_end=100.0,
        )
        camera.data.sensor_width = 36.0
        camera.data.sensor_height = 24.0
        camera.data.sensor_fit = "HORIZONTAL"
        return camera

    def projection_error(camera, obj):
        blinder.context.view_layer.update()
        scene = blinder.context.scene
        scene.render.resolution_x = RESOLUTION
        scene.render.resolution_y = RESOLUTION
        scene.render.resolution_percentage = 100
        scene.render.pixel_aspect_x = 1.0
        scene.render.pixel_aspect_y = 1.0
        local = local_positions(obj)
        matrix = np.array(obj.matrix_world, dtype=np.float64)
        world = local @ matrix[:3, :3].T + matrix[:3, 3]
        pixels, front, _matrix, _focal = project_world(camera, world, RESOLUTION, RESOLUTION)
        expected = np.empty((len(world), 2), dtype=np.float64)
        depth = np.empty(len(world), dtype=np.float64)
        for index, point in enumerate(world):
            ndc = world_to_camera_view(scene, camera, Vector(point.tolist()))
            expected[index, 0] = ndc.x * RESOLUTION
            expected[index, 1] = (1.0 - ndc.y) * RESOLUTION
            depth[index] = ndc.z
        error = np.hypot(pixels[:, 0] - expected[:, 0], pixels[:, 1] - expected[:, 1])
        mask = front & (depth > 0.0)
        assert np.any(mask), (
            camera.name,
            int(np.count_nonzero(front)),
            float(np.max(depth)) if len(depth) else None,
            tuple(float(v) for v in camera.matrix_world.translation),
        )
        return float(error[mask].max())

    def snapshot():
        names = tuple(sorted((obj.name, obj.type) for obj in blinder.data.objects))
        curves = len(blinder.data.curves) if hasattr(blinder.data, "curves") else 0
        hair = len(blinder.data.hair_curves) if hasattr(blinder.data, "hair_curves") else 0
        return names, curves, hair

    bare = create_grid("Bare", x_segments=2, y_segments=2, size=1.0, calc_uvs=False)
    no_uv = ref_maps(action={"export": {
        "object": bare.name,
        "maps": ["color"],
        "resolution": 8,
        "dir": OUT,
    }})
    assert no_uv["ok"] is False and no_uv["error"]["code"] == "NO_UV", no_uv
    bare.hide_render = True

    sphere = create_uv_sphere("Gradient", segments=SPHERE_SEGMENTS, rings=SPHERE_RINGS, radius=1.0)
    sphere_pos = local_positions(sphere)
    source_color = np.clip(0.50 + 0.06 * sphere_pos, 0.0, 1.0)
    paint_color(sphere, source_color)
    color_cameras = [
        make_camera("ColorXP", (3.2, 0.0, 0.0), look=(0.0, 0.0, 0.0), rotation=None),
        make_camera("ColorXN", (-3.2, 0.0, 0.0), look=(0.0, 0.0, 0.0), rotation=None),
        make_camera("ColorZP", (0.0, 0.0, 3.2), look=(0.0, 0.0, 0.0), rotation=None),
        make_camera("ColorZN", (0.0, 0.0, -3.2), look=(0.0, 0.0, 0.0), rotation=None),
    ]
    color_projection = max(projection_error(camera, sphere) for camera in color_cameras)
    assert color_projection < 0.05, color_projection
    references = []
    for camera in color_cameras:
        path = os.path.join(OUT, camera.name + ".png")
        render_view(
            path,
            targets=sphere,
            camera=camera.name,
            resolution=(RESOLUTION, RESOLUTION),
            samples=1,
            transparent=True,
            auto_light=False,
            device="CPU",
            mode="attribute",
            attribute="src_color",
        )
        references.append({"image": path, "camera": camera.name, "name": camera.name, "role": "color"})
    color_result = ref_maps(action={"sample": {
        "object": sphere.name,
        "kind": "albedo",
        "maps": ["color", "confidence"],
        "references": references,
        "blend": {"min_cos": 0.2, "edge_margin_px": 2, "cos_pow": 3, "stat": "mean"},
        "fill": {"low_confidence": "none"},
        "color": {"space": "linear_srgb", "delight": "none"},
        "verify": {"reproject": False},
    }})
    assert color_result["ok"] is True, color_result
    assert sum(view["verts_used"] for view in color_result["per_view"]) > 0, color_result["per_view"]
    recovered = read_color(sphere.data, "ref_color")
    confidence = read_float(sphere.data, "ref_confidence")
    confident = confidence >= 0.35
    assert int(confident.sum()) >= 8, (int(confident.sum()), color_result["coverage"])
    level_error = np.abs(srgb_levels(recovered) - srgb_levels(source_color)).max(axis=1)
    color_max_levels = float(level_error[confident].max())
    color_mean_levels = float(level_error[confident].mean())
    source_levels = srgb_levels(source_color[confident])
    color_span_levels = float((source_levels.max(axis=0) - source_levels.min(axis=0)).max())
    assert color_max_levels <= 3.0, (color_max_levels, color_mean_levels, color_span_levels)
    assert color_span_levels >= 8.0, color_span_levels
    sphere.hide_render = True

    plane = create_grid(
        "Stripe",
        x_segments=GRID_SEGMENTS,
        y_segments=GRID_SEGMENTS,
        size=2.0,
        calc_uvs=False,
    )
    plane_pos = local_positions(plane)
    stripe = 0.08 + 0.84 * (0.5 + 0.5 * np.sin(plane_pos[:, 0] * (2.0 * math.pi * STRIPE_CYCLES / 2.0)))
    paint_color(plane, np.repeat(stripe[:, None], 3, axis=1))
    stripe_camera = make_camera("StripeCam", (0.0, 0.0, 4.0), look=(0.0, 0.0, 0.0), rotation=None)
    direction_projection = projection_error(stripe_camera, plane)
    assert direction_projection < 0.05, direction_projection
    stripe_path = os.path.join(OUT, "stripe.png")
    render_view(
        stripe_path,
        targets=plane,
        camera=stripe_camera.name,
        resolution=(RESOLUTION, RESOLUTION),
        samples=1,
        transparent=True,
        auto_light=False,
        device="CPU",
        mode="attribute",
        attribute="src_color",
    )
    direction_result = ref_maps(action={"sample": {
        "object": plane.name,
        "kind": "custom",
        "maps": ["direction", "confidence"],
        "references": [{
            "image": stripe_path,
            "camera": stripe_camera.name,
            "name": "stripe",
            "role": "direction",
        }],
        "priors": {"direction_root": [0.0, -2.0, 0.0]},
        "direction": {"scale_px": 3, "min_coherence": 0.15},
        "blend": {"min_cos": 0.2, "edge_margin_px": 2, "cos_pow": 3},
        "fill": {"low_confidence": "none"},
        "verify": {"reproject": False},
    }})
    assert direction_result["ok"] is True, direction_result
    direction = read_vector(plane.data, "ref_direction")
    direction_confidence = read_float(plane.data, "ref_confidence")
    measured = (direction_confidence >= 0.25) & (np.linalg.norm(direction, axis=1) > 0.5)
    assert int(measured.sum()) >= 16, (int(measured.sum()), direction_result.get("direction"))
    unit = direction[measured] / np.linalg.norm(direction[measured], axis=1, keepdims=True)
    dots = np.clip(unit @ np.array([0.0, 1.0, 0.0]), -1.0, 1.0)
    signed = np.degrees(np.arccos(dots))
    unsigned = np.minimum(signed, 180.0 - signed)
    direction_mean_deg = float(signed.mean())
    direction_unsigned_deg = float(unsigned.mean())
    assert direction_mean_deg < 5.0, (direction_mean_deg, direction_unsigned_deg, int(measured.sum()))

    before = snapshot()
    groom = ref_maps(action={"to_groom": {"object": plane.name, "dry_run": True}})
    after = snapshot()
    assert groom["ok"] is True, groom
    assert groom["committed"] is False and groom["created"] == [], groom
    assert groom["guide_count"] >= 1, groom
    call = groom["call"]
    assert call["tool"] == "blinder_groom_guides", call
    assert call["method"] == "groom.guides", call
    guides = call["arguments"]["guides"]
    assert isinstance(guides, list) and guides, call
    assert all(isinstance(name, str) and name for name in guides), call
    assert before == after, (before, after)

    print(MARKER + json.dumps({
        "resolution": RESOLUTION,
        "sphere_segments": SPHERE_SEGMENTS,
        "sphere_rings": SPHERE_RINGS,
        "sphere_vertices": len(sphere.data.vertices),
        "color_views": COLOR_VIEWS,
        "samples": 1,
        "unlit": True,
        "grid_segments": GRID_SEGMENTS,
        "grid_vertices": len(plane.data.vertices),
        "stripe_cycles": STRIPE_CYCLES,
        "direction_views": 1,
        "projection_error_px": max(color_projection, direction_projection),
        "color_confident": int(confident.sum()),
        "color_max_levels": color_max_levels,
        "color_mean_levels": color_mean_levels,
        "color_span_levels": color_span_levels,
        "color_warnings": [item.get("code") for item in color_result.get("warnings", [])],
        "direction_confident": int(measured.sum()),
        "direction_mean_deg": direction_mean_deg,
        "direction_unsigned_deg": direction_unsigned_deg,
        "direction_warnings": [item.get("code") for item in direction_result.get("warnings", [])],
        "guide_count": groom["guide_count"],
        "guide_call": call,
        "guide_created": groom["created"],
        "objects_unchanged": before == after,
        "no_uv": no_uv["error"]["code"],
        "ref_maps_registered": "blinder_ref_maps" in TOOLS,
        "retopo_registered": "blinder_retopo" in TOOLS,
        "uv_registered": "blinder_uv_pipeline" in TOOLS,
    }))
"""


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
    tmp = tempfile.mkdtemp(prefix="blinder_ref_maps_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(source)
        proc = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def script_source(out: str) -> str:
    source = textwrap.dedent(_SCRIPT).lstrip("\n")
    return source.replace("__OUT__", repr(out)).replace("__MARKER__", repr(MARKER))


def test_ref_maps(blinder_bin: str) -> None:
    start = time.monotonic()
    out = tempfile.mkdtemp(prefix="blinder_ref_maps_out_")
    try:
        result = launch_script(blinder_bin, script_source(out))
    finally:
        shutil.rmtree(out, ignore_errors=True)

    assert result["ref_maps_registered"] is True, result
    assert result["retopo_registered"] is True, result
    assert result["uv_registered"] is True, result
    assert result["no_uv"] == "NO_UV", result
    assert result["projection_error_px"] < 0.05, result
    assert result["color_views"] == 4 and result["samples"] == 1 and result["unlit"] is True, result
    assert result["color_confident"] >= 8, result
    assert result["color_max_levels"] <= 3.0, result
    assert result["color_span_levels"] >= 8.0, result
    assert result["direction_views"] == 1, result
    assert result["direction_confident"] >= 16, result
    assert result["direction_mean_deg"] < 5.0, result
    call = result["guide_call"]
    assert result["guide_count"] >= 1, result
    assert call["tool"] == "blinder_groom_guides", result
    assert call["method"] == "groom.guides", result
    guides = call["arguments"]["guides"]
    assert isinstance(guides, list) and guides, result
    assert all(isinstance(name, str) and name for name in guides), result
    assert result["guide_created"] == [], result
    assert result["objects_unchanged"] is True, result
    elapsed = time.monotonic() - start
    print(
        f"[PASS] test_ref_maps ({elapsed:.3f}s): "
        f"sphere {result['sphere_segments']}x{result['sphere_rings']} "
        f"({result['sphere_vertices']} verts) {result['color_views']} views at {result['resolution']}px, "
        f"colour max {result['color_max_levels']:.1f} levels "
        f"(mean {result['color_mean_levels']:.2f}, span {result['color_span_levels']:.1f}), "
        f"plane {result['grid_segments']}x{result['grid_segments']} "
        f"({result['grid_vertices']} verts) {result['stripe_cycles']} cycles, "
        f"direction {result['direction_mean_deg']:.3f} deg "
        f"(unsigned {result['direction_unsigned_deg']:.3f}), "
        f"guides {result['guide_count']} via {call['tool']}, "
        f"projection {result['projection_error_px']:.4f} px"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_ref_maps(args.blinder)


if __name__ == "__main__":
    main()
