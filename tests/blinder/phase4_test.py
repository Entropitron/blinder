#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""End-to-end tests for Blinder Phase 4 inspection, PBR baking, and diagnostic renders.

Usage:
    python3 tests/blinder/phase4_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import math
import os
import queue
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import zlib
from collections import Counter
from typing import Any


MARKER = "BLINDER_PHASE4_JSON:"

ERR_INVALID_PARAMS = -32602

STARTUP_TIMEOUT_S = 180.0
RPC_TIMEOUT_S = 180.0

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def run_blinder(
    blinder_bin: str,
    args: list[str],
    timeout: int = 180,
) -> tuple[subprocess.CompletedProcess[str], float]:
    start = time.monotonic()
    proc = subprocess.run(
        [blinder_bin, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    elapsed = time.monotonic() - start
    return proc, elapsed


def extract_json_marker(stdout: str, marker: str = MARKER) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(marker):
            found = json.loads(line[len(marker):])
    if found is None:
        raise AssertionError(f"Expected marker {marker!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(
    blinder_bin: str,
    source: str,
    *,
    timeout: int = 300,
) -> tuple[dict[str, Any], float, str]:
    """Run a Blender Python script and return ``(payload, elapsed, tmpdir)``.

    The caller must delete ``tmpdir`` (the script's ``OUTDIR``). On failure the
    directory is removed before the exception propagates.
    """
    tmp = tempfile.mkdtemp(prefix="blinder_phase4_")
    try:
        script_path = os.path.join(tmp, "script.py")
        header = f"OUTDIR = {tmp!r}\n"
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(header + textwrap.dedent(source).lstrip("\n"))
        proc, elapsed = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}) in {elapsed:.3f}s:\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout), elapsed, tmp
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def _pass(name: str, elapsed: float, detail: str) -> None:
    print(f"[PASS] {name} ({elapsed:.3f}s): {detail}")


def _dump(value: Any) -> str:
    try:
        return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, default=str)
    except TypeError:
        return repr(value)


def _almost(actual: Any, expected: Any, eps: float = 1e-4) -> bool:
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(expected)
            and all(_almost(a, b, eps) for a, b in zip(actual, expected))
        )
    return abs(float(actual) - float(expected)) <= eps


def _expect_close(actual: Any, expected: Any, what: str, eps: float = 1e-4) -> None:
    if not _almost(actual, expected, eps):
        raise AssertionError(f"{what}: expected {expected!r}, got {actual!r}")


def _srgb_byte(linear: float) -> int:
    """Quantize a scene-linear channel to an 8-bit sRGB PNG sample."""
    if linear <= 0.0031308:
        encoded = 12.92 * linear
    else:
        encoded = 1.055 * (linear ** (1.0 / 2.4)) - 0.055
    return int(math.floor(encoded * 255.0 + 0.5))


def _png_signature_ok(path: str) -> bool:
    with open(path, "rb") as fh:
        return fh.read(8).startswith(b"\x89PNG")


def read_png(path: str) -> tuple[int, int, int, int, list[tuple[int, ...]]]:
    """Decode a non-interlaced 8-bit or 16-bit PNG with zlib (stdlib only)."""
    with open(path, "rb") as fh:
        data = fh.read()
    if not data.startswith(PNG_SIGNATURE):
        raise AssertionError(f"{path} is missing the PNG signature, got {data[:8]!r}")
    pos = 8
    ihdr: tuple[int, ...] | None = None
    idat = bytearray()
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", chunk)
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break
    if ihdr is None:
        raise AssertionError(f"{path} has no IHDR chunk")
    width, height, bit_depth, color_type, _comp, _filt, interlace = ihdr
    if interlace != 0:
        raise AssertionError(f"{path} is interlaced; this decoder expects scanlines")
    if bit_depth not in (8, 16) or color_type not in (2, 6):
        raise AssertionError(f"{path} has unsupported PNG format bit_depth={bit_depth} color_type={color_type}")
    channels = 3 if color_type == 2 else 4
    raw = zlib.decompress(bytes(idat))
    bpp = channels * (bit_depth // 8)
    stride = width * bpp
    pixels: list[tuple[int, ...]] = []
    index = 0
    prev = bytearray(stride)
    for _y in range(height):
        if index >= len(raw):
            raise AssertionError(f"{path} ended before all scanlines were read")
        filter_type = raw[index]
        index += 1
        row = bytearray(raw[index:index + stride])
        index += stride
        if len(row) != stride:
            raise AssertionError(f"{path} has a short scanline")

        def _left(x: int, row_bytes: bytearray = row) -> int:
            return row_bytes[x - bpp] if x >= bpp else 0

        def _upleft(x: int) -> int:
            return prev[x - bpp] if x >= bpp else 0

        if filter_type == 1:
            for x in range(stride):
                row[x] = (row[x] + _left(x)) & 255
        elif filter_type == 2:
            for x in range(stride):
                row[x] = (row[x] + prev[x]) & 255
        elif filter_type == 3:
            for x in range(stride):
                row[x] = (row[x] + ((_left(x) + prev[x]) // 2)) & 255
        elif filter_type == 4:
            for x in range(stride):
                left = _left(x)
                up = prev[x]
                up_left = _upleft(x)
                estimate = left + up - up_left
                pa, pb, pc = abs(estimate - left), abs(estimate - up), abs(estimate - up_left)
                if pa <= pb and pa <= pc:
                    predictor = left
                elif pb <= pc:
                    predictor = up
                else:
                    predictor = up_left
                row[x] = (row[x] + predictor) & 255
        elif filter_type != 0:
            raise AssertionError(f"{path} uses unknown PNG filter {filter_type}")
        prev = row
        if bit_depth == 8:
            for x in range(width):
                pixels.append(tuple(row[x * channels:(x + 1) * channels]))
        else:
            for x in range(width):
                start = x * channels * 2
                pixels.append(tuple(struct.unpack(">" + "H" * channels, row[start:start + channels * 2])))
    if len(pixels) != width * height:
        raise AssertionError(f"{path} decoded {len(pixels)} pixels, expected {width * height}")
    return width, height, bit_depth, color_type, pixels


def _require_png_size(path: str, width: int, height: int) -> tuple[int, int, list[tuple[int, ...]]]:
    if not os.path.isfile(path) or os.path.getsize(path) <= 8:
        raise AssertionError(f"missing PNG: {path}")
    if not _png_signature_ok(path):
        raise AssertionError(f"{path} does not start with the PNG signature")
    got_w, got_h, bit_depth, _color_type, pixels = read_png(path)
    if (got_w, got_h) != (width, height):
        raise AssertionError(f"{path} is {got_w}x{got_h}, expected {width}x{height}")
    return bit_depth, len(pixels), pixels


def _stdev(values: list[float]) -> float:
    if not values:
        raise AssertionError("cannot compute stdev of an empty sample")
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / len(values)
    return math.sqrt(variance)


def _lit_rgb(pixels: list[tuple[int, ...]]) -> list[tuple[int, int, int]]:
    lit = [tuple(pixel[:3]) for pixel in pixels if any(channel != 0 for channel in pixel[:3])]
    if not lit:
        raise AssertionError("bake image has no non-black texels")
    return lit  # type: ignore[return-value]


def _assert_exact_lit(path: str, expected: tuple[int, int, int], *, what: str, size: int = 64) -> None:
    _bit_depth, _count, pixels = _require_png_size(path, size, size)
    lit = _lit_rgb(pixels)
    bad = [pixel for pixel in lit if pixel != expected]
    if bad:
        raise AssertionError(
            f"{what}: {len(bad)}/{len(lit)} lit texels differ from {expected}, e.g. {bad[0]} in {path}"
        )


def _assert_mode_frac(
    samples: list[tuple[int, int, int]],
    expected: tuple[int, int, int],
    *,
    what: str,
    minimum: float,
) -> float:
    counts = Counter(samples)
    mode, count = counts.most_common(1)[0]
    fraction = count / len(samples)
    if mode != expected or fraction < minimum:
        raise AssertionError(
            f"{what}: mode {mode} covers {fraction:.3f} of {len(samples)} texels, expected {expected} >= {minimum:.0%}"
        )
    return fraction


def assert_self_bake_pngs(maps: dict[str, Any], orm: dict[str, Any] | None) -> str:
    """Check self-baked PBR PNGs against the quantized metallic cube."""
    base = (_srgb_byte(0.8), _srgb_byte(0.2), _srgb_byte(0.1))
    # Metallic and roughness are Non-Color bakes, so the byte is the linear value.
    metallic = (int(math.floor(0.9 * 255.0 + 0.5)),) * 3
    roughness = (int(math.floor(0.25 * 255.0 + 0.5)),) * 3
    _assert_exact_lit(maps["base_color"]["filepath"], base, what="base_color")
    _assert_exact_lit(maps["metallic"]["filepath"], metallic, what="metallic")
    _assert_exact_lit(maps["roughness"]["filepath"], roughness, what="roughness")

    _bit_depth, _count, normal_pixels = _require_png_size(maps["normal"]["filepath"], 64, 64)
    if _bit_depth != 16:
        raise AssertionError(f"normal map bit depth is {_bit_depth}, expected 16")
    for pixel in normal_pixels:
        red, green, blue = (channel / 65535.0 for channel in pixel[:3])
        if abs(red - 0.5) > 0.002 or abs(green - 0.5) > 0.002 or abs(blue - 1.0) > 0.002:
            raise AssertionError(f"flat normal texel {pixel[:3]} is not ~(0.5, 0.5, 1.0)")

    _bit_depth, _count, ao_pixels = _require_png_size(maps["ao"]["filepath"], 64, 64)
    ao_lit = _lit_rgb(ao_pixels)
    ao_fraction = _assert_mode_frac(ao_lit, (255, 255, 255), what="ao", minimum=0.90)

    if not isinstance(orm, dict) or not orm.get("filepath"):
        raise AssertionError(f"pack_orm did not return an ORM image: {orm!r}")
    _bit_depth, _count, orm_pixels = _require_png_size(orm["filepath"], 64, 64)
    orm_lit = _lit_rgb(orm_pixels)
    rough_byte = roughness[0]
    metal_byte = metallic[0]
    drifted = [pixel for pixel in orm_lit if pixel[1] != rough_byte or pixel[2] != metal_byte]
    if drifted:
        raise AssertionError(f"ORM G/B drifted from roughness/metallic, e.g. {drifted[0]}")
    orm_fraction = _assert_mode_frac(
        orm_lit,
        (255, rough_byte, metal_byte),
        what="orm",
        minimum=0.90,
    )
    return (
        f"base_color {tuple(round(c / 255.0, 3) for c in base)} "
        f"metallic {metal_byte}/255 roughness {rough_byte}/255 "
        f"normal ~(0.5, 0.5, 1) ao mode {ao_fraction:.0%} orm mode {orm_fraction:.0%}"
    )


def assert_normal_variation(path: str, *, minimum_std: float = 0.01) -> float:
    _bit_depth, _count, pixels = _require_png_size(path, 64, 64)
    scale = 255.0 if _bit_depth == 8 else 65535.0
    stds = [
        _stdev([pixel[channel] / scale for pixel in pixels])
        for channel in range(3)
    ]
    peak = max(stds)
    unique = len({pixel[:3] for pixel in pixels})
    if peak <= minimum_std or unique < 2:
        raise AssertionError(
            f"{path} normal map is uniform (stds={stds}, unique={unique}); high-poly bevel was not transferred"
        )
    return peak


def assert_subject_visible(path: str, width: int, height: int, *, require_red: bool) -> str:
    _bit_depth, count, pixels = _require_png_size(path, width, height)
    if _bit_depth != 8:
        raise AssertionError(f"{path} bit depth {_bit_depth}, expected 8")
    red_std = _stdev([pixel[0] / 255.0 for pixel in pixels])
    if red_std <= 0.02:
        raise AssertionError(f"{path} pixel content is uniform (std {red_std:.4f})")
    background = pixels[0][:3]
    differ = sum(
        1
        for pixel in pixels
        if abs(pixel[0] - background[0]) + abs(pixel[1] - background[1]) + abs(pixel[2] - background[2]) > 30
    )
    if differ < int(count * 0.05):
        raise AssertionError(f"{path} has no framed subject against the corner background ({differ}/{count})")
    red_pixels = sum(1 for pixel in pixels if pixel[0] > 80 and pixel[0] > pixel[1] + 30 and pixel[0] > pixel[2] + 30)
    if require_red and red_pixels < int(count * 0.05):
        raise AssertionError(f"{path} does not show the red cube ({red_pixels}/{count} red pixels)")
    return f"std {red_std:.3f}, subject {differ}/{count}" + (f", red {red_pixels}" if require_red else "")


# ---------------------------------------------------------------------------
# 1. Device probe and Cycles configuration
# ---------------------------------------------------------------------------


def test_render_device_probe_and_configure(blinder_bin: str) -> None:
    tmp: str | None = None
    try:
        data, elapsed, tmp = launch_script(
            blinder_bin,
            """\
            import json

            import blinder

            import blinder

            def expect(cond, msg):
                if not cond:
                    raise AssertionError(msg)

            addon = blinder.context.preferences.addons.get("cycles")
            expect(addon is not None, "Cycles preferences addon is not registered")
            device_before = str(addon.preferences.compute_device_type)
            probe = blinder.probe_render_devices(apply=False)
            device_after = str(addon.preferences.compute_device_type)
            expect(device_after == device_before, (device_before, device_after))
            expect(probe.get("cycles_available") is True, probe)

            configured = blinder.configure_render(device="AUTO", samples=8, resolution=(160, 120))
            scene = blinder.context.scene
            expect(scene.render.engine == "CYCLES", scene.render.engine)
            expect(scene.render.resolution_x == 160, scene.render.resolution_x)
            expect(scene.render.resolution_y == 120, scene.render.resolution_y)
            expect(scene.render.resolution_percentage == 100, scene.render.resolution_percentage)
            expect(scene.cycles.samples == 8, scene.cycles.samples)
            expect(scene.cycles.device == configured["selected_device"], (scene.cycles.device, configured))
            expect(scene.render.image_settings.file_format == "PNG", scene.render.image_settings.file_format)
            oidn = bool(configured["capabilities"]["openimagedenoise"])
            expect(scene.cycles.use_denoising is oidn, (scene.cycles.use_denoising, oidn))

            payload = {
                "device_before": device_before,
                "device_after": device_after,
                "probe": probe,
                "configured": configured,
                "engine": scene.render.engine,
                "resolution": [scene.render.resolution_x, scene.render.resolution_y],
                "samples": scene.cycles.samples,
                "scene_device": scene.cycles.device,
            }
            print("BLINDER_PHASE4_JSON:" + json.dumps(payload))
            """,
        )
        if data["device_before"] != data["device_after"]:
            raise AssertionError(f"apply=False changed compute_device_type: {data['device_before']} -> {data['device_after']}")
        probe = data["probe"]
        for key in ("cycles_available", "selected_device", "active_backend", "devices", "capabilities"):
            if key not in probe:
                raise AssertionError(f"probe_render_devices missing {key}: {sorted(probe)}")
        if probe["cycles_available"] is not True:
            raise AssertionError(probe)
        if probe["selected_device"] not in ("CPU", "GPU"):
            raise AssertionError(probe["selected_device"])
        if not isinstance(probe["active_backend"], str) or not probe["active_backend"]:
            raise AssertionError(probe["active_backend"])
        if not isinstance(probe["devices"], list) or not probe["devices"]:
            raise AssertionError(probe["devices"])
        for device in probe["devices"]:
            if not isinstance(device, dict) or not {"name", "type", "backend"} <= set(device):
                raise AssertionError(f"device entry is incomplete: {device!r}")
        caps = probe["capabilities"]
        for key in ("openimagedenoise", "embree", "embree_gpu", "osl"):
            if not isinstance(caps.get(key), bool):
                raise AssertionError(f"capabilities[{key!r}] missing: {caps}")

        gpu_present = any(device["type"] not in ("CPU", "NONE") for device in probe["devices"])
        if gpu_present:
            if probe["selected_device"] != "GPU" or probe["cpu_fallback"] is not False:
                raise AssertionError(f"GPU host did not select GPU: {probe}")
        else:
            if probe["selected_device"] != "CPU" or probe["cpu_fallback"] is not True:
                raise AssertionError(f"CPU-only host did not fall back to CPU: {probe}")
            if probe["active_backend"] != "NONE":
                raise AssertionError(f"CPU fallback left active_backend={probe['active_backend']!r}")

        configured = data["configured"]
        if configured["selected_device"] != probe["selected_device"]:
            raise AssertionError(f"configure_render device {configured['selected_device']} != probe {probe['selected_device']}")
        if data["engine"] != "CYCLES" or data["resolution"] != [160, 120] or data["samples"] != 8:
            raise AssertionError(data)
        if data["scene_device"] != configured["selected_device"]:
            raise AssertionError(data)
        _pass(
            "test_render_device_probe_and_configure",
            elapsed,
            f"apply=False kept compute_device_type={data['device_before']}, "
            f"AUTO -> {data['scene_device']} via {probe['active_backend']}, "
            f"CYCLES {data['resolution'][0]}x{data['resolution'][1]} @ {data['samples']} samples",
        )
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# 2. Mesh and scene inspection
# ---------------------------------------------------------------------------


def test_mesh_and_scene_inspection(blinder_bin: str) -> None:
    tmp: str | None = None
    try:
        data, elapsed, tmp = launch_script(
            blinder_bin,
            """\
            import json

            import blinder

            def expect(cond, msg):
                if not cond:
                    raise AssertionError(msg)

            def report(obj):
                return blinder.inspect_mesh_geometry(obj)

            blinder.clear_scene()
            clean_obj = blinder.create_cube("CleanCube", size=2.0)
            blinder.assign_material(clean_obj, blinder.create_pbr_material("CleanMat", base_color=(0.2, 0.4, 0.6)))
            clean = report(clean_obj)

            blinder.clear_scene()
            inverted_obj = blinder.create_cube("InvertedCube", size=2.0)
            blinder.recalc_normals(inverted_obj, inside=True)
            blinder.assign_material(inverted_obj, blinder.create_pbr_material("InvertedMat"))
            inverted = report(inverted_obj)

            blinder.clear_scene()
            plane = report(blinder.create_plane("OpenPlane", size=2.0))

            blinder.clear_scene()
            nonmanifold = report(blinder.create_mesh(
                "NonManifold",
                [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, -1.0, 0.0), (0.0, 0.0, 1.0)],
                [(0, 1, 2), (0, 1, 3), (0, 1, 4)],
            ))

            blinder.clear_scene()
            left = blinder.create_cube("LeftCube", location=(0.0, 0.0, 0.0), calc_uvs=False)
            right = blinder.create_cube("RightCube", location=(5.0, 0.0, 0.0), calc_uvs=False)
            joined = blinder.join([left, right], name="JoinedCubes")
            joined.scale = (-1.0, 1.0, 1.0)
            disconnected = report(joined)

            blinder.clear_scene()
            bound_cube = blinder.create_cube("BoundCube", location=(2.0, -1.0, 0.5), size=2.0)
            blinder.assign_material(bound_cube, blinder.create_pbr_material("BoundMat", base_color=(0.9, 0.1, 0.1)))
            blinder.create_plane("BoundPlane", location=(10.0, 0.0, 0.0), size=2.0)
            blinder.create_light("Lamp", light_type="SUN", location=(0.0, 0.0, 5.0))
            blinder.create_camera("Cam", set_active=True)
            scene = blinder.inspect_scene()

            payload = {
                "clean": clean,
                "inverted": inverted,
                "plane": plane,
                "nonmanifold": nonmanifold,
                "disconnected": disconnected,
                "scene": scene,
            }
            print("BLINDER_PHASE4_JSON:" + json.dumps(payload))
            """,
        )

        clean = data["clean"]
        topo = clean["topology"]
        metrics = clean["metrics"]
        if topo["is_manifold"] is not True or topo["is_watertight"] is not True:
            raise AssertionError(f"clean cube is not watertight:\n{_dump(topo)}")
        _expect_close(metrics["signed_volume"], 8.0, "clean volume")
        _expect_close(metrics["surface_area"], 24.0, "clean area")
        if topo["connected_components"] != 1 or clean["issues"] != []:
            raise AssertionError(f"clean cube issues/components:\n{_dump(clean)}")

        inverted = data["inverted"]
        _expect_close(inverted["metrics"]["signed_volume"], -8.0, "inverted volume")
        if inverted["metrics"]["inverted_normals_suspected"] is not True:
            raise AssertionError(inverted["metrics"])
        if "inverted_normals_suspected" not in inverted["issues"]:
            raise AssertionError(inverted["issues"])

        plane = data["plane"]
        if plane["topology"]["is_watertight"] is not False or plane["topology"]["boundary_edges"] != 4:
            raise AssertionError(plane["topology"])
        if "open_boundary" not in plane["issues"]:
            raise AssertionError(plane["issues"])

        nonmanifold = data["nonmanifold"]
        if nonmanifold["topology"]["is_manifold"] is not False or nonmanifold["topology"]["non_manifold_edges"] < 1:
            raise AssertionError(nonmanifold["topology"])
        if "non_manifold" not in nonmanifold["issues"]:
            raise AssertionError(nonmanifold["issues"])

        disconnected = data["disconnected"]
        if disconnected["topology"]["connected_components"] != 2:
            raise AssertionError(disconnected["topology"])
        for issue in ("negative_scale", "missing_uvs", "missing_material"):
            if issue not in disconnected["issues"]:
                raise AssertionError(f"joined mesh missing {issue}: {disconnected['issues']}")
        if disconnected["transform"]["has_negative_scale"] is not True:
            raise AssertionError(disconnected["transform"])

        scene = data["scene"]
        _expect_close(scene["bounds_world"]["min"], [1.0, -2.0, -0.5], "scene min")
        _expect_close(scene["bounds_world"]["max"], [11.0, 1.0, 1.5], "scene max")
        _expect_close(scene["bounds_world"]["center"], [6.0, -0.5, 0.5], "scene center")
        _expect_close(scene["bounds_world"]["dimensions"], [10.0, 3.0, 2.0], "scene dimensions")
        _expect_close(scene["bounds_world"]["bounding_sphere_radius"], math.sqrt(28.25), "scene radius", eps=1e-4)
        if scene["counts_by_type"] != {"CAMERA": 1, "LIGHT": 1, "MESH": 2}:
            raise AssertionError(scene["counts_by_type"])
        if scene["totals"] != {
            "mesh_objects": 2,
            "vertices": 12,
            "triangles": 14,
            "materials": 1,
            "images": 0,
        }:
            raise AssertionError(scene["totals"])
        if scene["object_count"] != 4 or scene["active_camera"] != "Cam":
            raise AssertionError(scene)
        issue_pairs = [(item["object"], item["issue"]) for item in scene["issues"]]
        if ("BoundPlane", "open_boundary") not in issue_pairs or ("BoundPlane", "missing_material") not in issue_pairs:
            raise AssertionError(scene["issues"])
        if any(item["object"] == "BoundCube" for item in scene["issues"]):
            raise AssertionError(f"clean cube was flagged in the scene aggregate:\n{_dump(scene['issues'])}")
        by_name = {mesh["name"]: mesh for mesh in scene["meshes"]}
        _expect_close(by_name["BoundCube"]["metrics"]["signed_volume"], 8.0, "scene cube volume")
        if by_name["BoundPlane"]["topology"]["boundary_edges"] != 4:
            raise AssertionError(by_name["BoundPlane"]["topology"])

        _pass(
            "test_mesh_and_scene_inspection",
            elapsed,
            "watertight cube vol 8 area 24, inverted vol -8, "
            f"plane boundary {plane['topology']['boundary_edges']}, "
            f"non-manifold edges {nonmanifold['topology']['non_manifold_edges']}, "
            "joined components 2, scene bounds 10x3x2",
        )
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# 3. Synchronous PBR baking
# ---------------------------------------------------------------------------


def test_synchronous_pbr_baking(blinder_bin: str) -> None:
    tmp: str | None = None
    try:
        data, elapsed, tmp = launch_script(
            blinder_bin,
            """\
            import json
            import os

            import blinder

            import blinder

            def expect(cond, msg):
                if not cond:
                    raise AssertionError(msg)

            def node_ids(material):
                return sorted(node.bl_idname for node in material.node_tree.nodes)

            def selection_state():
                view_layer = blinder.context.view_layer
                active = view_layer.objects.active
                selected = []
                for obj in view_layer.objects:
                    if obj is not None and obj.select_get():
                        selected.append(obj.name)
                return {
                    "selected": sorted(selected),
                    "active": None if active is None else active.name,
                }

            def select_only(target):
                view_layer = blinder.context.view_layer
                for obj in list(view_layer.objects):
                    if obj is None:
                        continue
                    obj.select_set(obj == target)
                view_layer.objects.active = target

            def scene_state():
                scene = blinder.context.scene
                return {
                    "engine": scene.render.engine,
                    "samples": scene.cycles.samples,
                    "device": scene.cycles.device,
                    "denoising": scene.cycles.use_denoising,
                    "objects": sorted(obj.name for obj in blinder.data.objects),
                    "materials": sorted(mat.name for mat in blinder.data.materials),
                    "images": sorted(img.name for img in blinder.data.images),
                }

            blinder.clear_scene()
            cube = blinder.create_cube("BakeCube", size=2.0)
            material = blinder.create_pbr_material(
                "BakeMat",
                base_color=(0.8, 0.2, 0.1),
                metallic=0.9,
                roughness=0.25,
            )
            blinder.assign_material(cube, material)
            sentinel = blinder.create_cube("Sentinel", location=(8.0, 0.0, 0.0))
            select_only(sentinel)
            nodes_before = node_ids(material)
            selected_before = selection_state()
            scene_before = scene_state()

            baked = blinder.bake_pbr(
                cube,
                os.path.join(OUTDIR, "self"),
                maps=("base_color", "roughness", "metallic", "normal", "ao"),
                width=64,
                height=64,
                samples=4,
                margin=2,
                pack_orm=True,
            )
            nodes_after = node_ids(material)
            selected_after = selection_state()
            forbidden = {"ShaderNodeEmission", "ShaderNodeTexImage"}
            expect(forbidden.isdisjoint(nodes_after), nodes_after)
            expect(nodes_after == nodes_before, (nodes_before, nodes_after))
            expect(selected_after == selected_before, (selected_before, selected_after))

            blinder.clear_scene()
            high = blinder.create_cube("HighPoly", size=2.0)
            blinder.add_modifier(high, "BEVEL", name="Bevel", width=0.12, segments=2)
            low = blinder.create_cube("LowPoly", size=2.0)
            high_mat = blinder.create_pbr_material("HighMat", base_color=(0.2, 0.6, 0.3), roughness=0.4)
            low_mat = blinder.create_pbr_material("LowMat", base_color=(0.5, 0.5, 0.5))
            blinder.assign_material(high, high_mat)
            blinder.assign_material(low, low_mat)
            sentinel = blinder.create_cube("Sentinel", location=(8.0, 0.0, 0.0))
            select_only(sentinel)
            high_low_nodes_before = {"HighMat": node_ids(high_mat), "LowMat": node_ids(low_mat)}
            high_low_selected_before = selection_state()
            high_low_scene_before = scene_state()
            transferred = blinder.bake_pbr(
                low,
                os.path.join(OUTDIR, "hilo"),
                source_objects=[high],
                maps=("normal", "base_color"),
                width=64,
                height=64,
                samples=4,
                cage_extrusion=0.2,
            )
            high_low_nodes_after = {"HighMat": node_ids(high_mat), "LowMat": node_ids(low_mat)}
            expect(high_low_nodes_after == high_low_nodes_before, (high_low_nodes_before, high_low_nodes_after))
            for ids in high_low_nodes_after.values():
                expect(forbidden.isdisjoint(ids), ids)
            expect(selection_state() == high_low_selected_before, (high_low_selected_before, selection_state()))
            scene_after = scene_state()
            expect(scene_after["engine"] == high_low_scene_before["engine"], (high_low_scene_before, scene_after))
            expect(scene_after["samples"] == high_low_scene_before["samples"], (high_low_scene_before, scene_after))
            expect(scene_after["device"] == high_low_scene_before["device"], (high_low_scene_before, scene_after))
            expect(scene_after["denoising"] == high_low_scene_before["denoising"], (high_low_scene_before, scene_after))
            temps = [
                name
                for name in scene_after["objects"] + scene_after["materials"] + scene_after["images"]
                if name.startswith("__blinder")
            ]
            expect(temps == [], temps)

            blinder.clear_scene()
            bare = blinder.create_cube("NoUV", calc_uvs=False)
            missing_uv_error = None
            try:
                blinder.bake_pbr(bare, os.path.join(OUTDIR, "nouv"), maps=("base_color",), width=16, height=16, samples=1)
            except ValueError as exc:
                missing_uv_error = str(exc)
            expect(missing_uv_error is not None, "baking a mesh with no UV layer did not raise ValueError")

            payload = {
                "self": baked,
                "nodes_before": nodes_before,
                "nodes_after": nodes_after,
                "selected_before": selected_before,
                "selected_after": selected_after,
                "scene_before_engine": scene_before["engine"],
                "transferred": transferred,
                "high_low_nodes_after": high_low_nodes_after,
                "missing_uv_error": missing_uv_error,
            }
            print("BLINDER_PHASE4_JSON:" + json.dumps(payload))
            """,
            timeout=300,
        )
        summary = assert_self_bake_pngs(data["self"]["maps"], data["self"]["orm"])
        if data["nodes_after"] != data["nodes_before"]:
            raise AssertionError(data["nodes_after"])
        if "ShaderNodeEmission" in data["nodes_after"] or "ShaderNodeTexImage" in data["nodes_after"]:
            raise AssertionError(data["nodes_after"])
        if data["selected_after"] != data["selected_before"] or data["selected_after"]["active"] != "Sentinel":
            raise AssertionError((data["selected_before"], data["selected_after"]))
        normal_std = assert_normal_variation(data["transferred"]["maps"]["normal"]["filepath"])
        high_base = (_srgb_byte(0.2), _srgb_byte(0.6), _srgb_byte(0.3))
        _assert_exact_lit(
            data["transferred"]["maps"]["base_color"]["filepath"],
            high_base,
            what="high-to-low base_color",
        )
        for ids in data["high_low_nodes_after"].values():
            if "ShaderNodeEmission" in ids or "ShaderNodeTexImage" in ids:
                raise AssertionError(ids)
        if not data["missing_uv_error"] or "no UV layer" not in data["missing_uv_error"]:
            raise AssertionError(data["missing_uv_error"])
        _pass(
            "test_synchronous_pbr_baking",
            elapsed,
            f"{summary}; high-to-low normal std {normal_std:.3f}; "
            "nodes and Sentinel selection restored; no-UV ValueError",
        )
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# 4. Multi-view diagnostic renders
# ---------------------------------------------------------------------------


def test_multiview_diagnostic_renders(blinder_bin: str) -> None:
    tmp: str | None = None
    try:
        data, elapsed, tmp = launch_script(
            blinder_bin,
            """\
            import json
            import os

            import blinder

            import blinder

            def expect(cond, msg):
                if not cond:
                    raise AssertionError(msg)

            def snapshot():
                scene = blinder.context.scene
                return {
                    "engine": scene.render.engine,
                    "camera": None if scene.camera is None else scene.camera.name,
                    "resolution": [
                        scene.render.resolution_x,
                        scene.render.resolution_y,
                        scene.render.resolution_percentage,
                    ],
                    "filepath": scene.render.filepath,
                    "film_transparent": scene.render.film_transparent,
                    "image_settings": [
                        scene.render.image_settings.file_format,
                        scene.render.image_settings.color_mode,
                        scene.render.image_settings.color_depth,
                    ],
                    "samples": scene.cycles.samples,
                    "device": scene.cycles.device,
                    "denoising": scene.cycles.use_denoising,
                    "world": None if scene.world is None else scene.world.name,
                    "cameras": sorted(cam.name for cam in blinder.data.cameras),
                    "lights": sorted(light.name for light in blinder.data.lights),
                    "worlds": sorted(world.name for world in blinder.data.worlds),
                    "objects": sorted(obj.name for obj in blinder.data.objects),
                }

            blinder.clear_scene()
            cube = blinder.create_cube("RedCube", location=(2.0, -1.0, 0.5), size=2.0)
            blinder.assign_material(
                cube,
                blinder.create_pbr_material("RedMat", base_color=(0.9, 0.1, 0.1), metallic=0.0, roughness=0.4),
            )
            expect(list(blinder.data.cameras) == [], [cam.name for cam in blinder.data.cameras])
            expect(list(blinder.data.lights) == [], [light.name for light in blinder.data.lights])
            before = snapshot()
            single = blinder.render_view(
                os.path.join(OUTDIR, "single.png"),
                resolution=(96, 96),
                samples=4,
            )
            after_single = snapshot()
            expect(after_single == before, (before, after_single))
            multi = blinder.render_multiview(
                os.path.join(OUTDIR, "multi"),
                views=(
                    "front",
                    "right",
                    "top",
                    {"name": "hero", "azimuth_deg": 45, "elevation_deg": 20},
                ),
                resolution=(96, 96),
                samples=4,
                contact_sheet=True,
                contact_sheet_cols=2,
            )
            after_multi = snapshot()
            expect(after_multi == before, (before, after_multi))
            leftovers = [
                name
                for name in after_multi["objects"] + after_multi["cameras"] + after_multi["lights"] + after_multi["worlds"]
                if name.startswith("__blinder")
            ]
            expect(leftovers == [], leftovers)
            payload = {
                "before": before,
                "after_single": after_single,
                "after_multi": after_multi,
                "single": single,
                "multi": multi,
            }
            print("BLINDER_PHASE4_JSON:" + json.dumps(payload))
            """,
            timeout=300,
        )
        if data["after_single"] != data["before"] or data["after_multi"] != data["before"]:
            raise AssertionError(
                "render settings or temporary datablocks were not restored:\n"
                f"before:\n{_dump(data['before'])}\n"
                f"after single:\n{_dump(data['after_single'])}\n"
                f"after multi:\n{_dump(data['after_multi'])}"
            )
        for bucket in ("cameras", "lights", "worlds"):
            if data["after_multi"][bucket] != data["before"][bucket]:
                raise AssertionError(f"leftover {bucket}: {data['after_multi'][bucket]}")
        if any(name.startswith("__blinder") for name in data["after_multi"]["objects"]):
            raise AssertionError(data["after_multi"]["objects"])

        single_path = data["single"]["view"]["filepath"]
        if data["single"]["view"]["width"] != 96 or data["single"]["view"]["height"] != 96:
            raise AssertionError(data["single"]["view"])
        _expect_close(data["single"]["bounds_world"]["center"], [2.0, -1.0, 0.5], "single center")
        single_detail = assert_subject_visible(single_path, 96, 96, require_red=True)

        views = data["multi"]["views"]
        expected_names = ["front", "right", "top", "hero"]
        if [view["name"] for view in views] != expected_names:
            raise AssertionError([view["name"] for view in views])
        view_details = []
        for view in views:
            if view["width"] != 96 or view["height"] != 96:
                raise AssertionError(view)
            view_details.append(assert_subject_visible(view["filepath"], 96, 96, require_red=True))
        sheet = data["multi"]["contact_sheet"]
        sheet_side = 2 * 96 + 3 * 8
        if sheet_side != 216:
            raise AssertionError(sheet_side)
        sheet_detail = assert_subject_visible(sheet, sheet_side, sheet_side, require_red=True)
        _pass(
            "test_multiview_diagnostic_renders",
            elapsed,
            f"single {single_detail}; {len(views)} views 96x96; "
            f"contact sheet {sheet_side}x{sheet_side} ({sheet_detail}); "
            "no leftover cameras, lights, or worlds",
        )
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# 5. Persistent worker RPC
# ---------------------------------------------------------------------------


class _PipePump:
    def __init__(self, stream: Any, line_queue: queue.Queue[str | None] | None = None) -> None:
        self.lines: list[str] = []
        self.error: BaseException | None = None
        self._queue = line_queue
        self._thread = threading.Thread(target=self._run, args=(stream,), daemon=True)
        self._thread.start()

    def _run(self, stream: Any) -> None:
        try:
            for line in stream:
                self.lines.append(line)
                if self._queue is not None:
                    self._queue.put(line)
        except BaseException as exc:  # noqa: BLE001 - surfaced to the test thread
            self.error = exc
        finally:
            if self._queue is not None:
                self._queue.put(None)

    def join(self, timeout: float = 5.0) -> None:
        self._thread.join(timeout=timeout)

    def text(self) -> str:
        return "".join(self.lines)


class WorkerSession:
    """Stdio JSON-RPC client for one ``blinder -c serve`` process."""

    def __init__(self, blinder_bin: str) -> None:
        self.command = [blinder_bin, "-c", "serve"]
        self.proc = subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            start_new_session=True,
        )
        self._out_q: queue.Queue[str | None] = queue.Queue()
        assert self.proc.stdout is not None and self.proc.stderr is not None
        self._stdout_pump = _PipePump(self.proc.stdout, self._out_q)
        self._stderr_pump = _PipePump(self.proc.stderr)
        self._next_id = 1
        self._closed = False
        self.responses_read = 0

    def __enter__(self) -> WorkerSession:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        self.close()
        return False

    def _diagnostics(self) -> str:
        return (
            f"command: {self.command!r}\n"
            f"pid: {self.proc.pid} returncode: {self.proc.poll()}\n"
            f"--- stderr ---\n{self._stderr_pump.text()[-4000:]}"
        )

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = RPC_TIMEOUT_S,
    ) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            body["params"] = params
        if self.proc.poll() is not None or self.proc.stdin is None:
            raise AssertionError(f"worker is not running.\n{self._diagnostics()}")
        self.proc.stdin.write(json.dumps(body, separators=(",", ":")) + "\n")
        self.proc.stdin.flush()
        effective = timeout if self.responses_read else max(timeout, STARTUP_TIMEOUT_S)
        try:
            line = self._out_q.get(timeout=effective)
        except queue.Empty as exc:
            raise AssertionError(
                f"{method} id={req_id}: timed out after {effective:.1f}s.\n{self._diagnostics()}"
            ) from exc
        if line is None:
            raise AssertionError(f"{method} id={req_id}: stdout closed.\n{self._diagnostics()}")
        self.responses_read += 1
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AssertionError(f"{method} id={req_id}: not JSON: {line!r}\n{self._diagnostics()}") from exc
        if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0" or payload.get("id") != req_id:
            raise AssertionError(f"{method} id={req_id}: bad envelope:\n{_dump(payload)}")
        if ("result" in payload) == ("error" in payload):
            raise AssertionError(f"{method} id={req_id}: expected one of result/error:\n{_dump(payload)}")
        return payload

    def ok(self, response: dict[str, Any], *, what: str) -> dict[str, Any]:
        if "error" in response:
            raise AssertionError(f"{what}: expected a result, got error:\n{_dump(response)}\n{self._diagnostics()}")
        result = response["result"]
        if not isinstance(result, dict):
            raise AssertionError(f"{what}: expected a result object, got {result!r}")
        return result

    def error(self, response: dict[str, Any], code: int, *, what: str) -> dict[str, Any]:
        if "error" not in response:
            raise AssertionError(f"{what}: expected error {code}, got:\n{_dump(response)}")
        err = response["error"]
        if not isinstance(err, dict) or err.get("code") != code:
            raise AssertionError(f"{what}: expected error {code}, got:\n{_dump(response)}")
        if not isinstance(err.get("message"), str) or not err["message"]:
            raise AssertionError(f"{what}: empty error message:\n{_dump(response)}")
        return err

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self.proc.poll() is None:
                try:
                    self.request("shutdown", timeout=20.0)
                except Exception:
                    pass
            if self.proc.stdin is not None and not self.proc.stdin.closed:
                try:
                    self.proc.stdin.close()
                except OSError:
                    pass
            try:
                self.proc.wait(timeout=20.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self.proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    self.proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(self.proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
        finally:
            self._stdout_pump.join()
            self._stderr_pump.join()


def test_worker_phase4_rpc(blinder_bin: str) -> None:
    started = time.monotonic()
    tmp = tempfile.mkdtemp(prefix="blinder_phase4_rpc_")
    try:
        spec = {
            "schema_version": "1.0",
            "name": "Phase4",
            "units": "meters",
            "materials": {
                "RpcMat": {"pbr": {"base_color": [0.8, 0.2, 0.1, 1.0], "metallic": 0.9, "roughness": 0.25}}
            },
            "objects": [
                {
                    "name": "RpcCube",
                    "kind": "cube",
                    "params": {"size": 2.0},
                    "location": [2.0, -1.0, 0.5],
                    "material": "RpcMat",
                }
            ],
        }

        bake_dir = os.path.join(tmp, "bake")
        view_path = os.path.join(tmp, "view.png")
        multi_dir = os.path.join(tmp, "multi")
        with WorkerSession(blinder_bin) as session:
            ping = session.ok(session.request("ping"), what="ping")
            if ping.get("pong") is not True:
                raise AssertionError(f"worker ping failed:\n{_dump(ping)}")

            created = session.ok(
                session.request("scene_ir.compile", {"spec": spec, "clear": True}),
                what="compile RpcCube",
            )
            created_names = created.get("objects_created", [])
            if "RpcCube" not in created_names:
                raise AssertionError(f"compile did not create RpcCube:\n{_dump(created)}")

            probe = session.ok(session.request("render.probe", {}), what="render.probe")
            for key in ("cycles_available", "selected_device", "active_backend", "devices", "capabilities"):
                if key not in probe:
                    raise AssertionError(f"render.probe missing {key}:\n{_dump(probe)}")
            if probe["cycles_available"] is not True or probe["selected_device"] not in ("CPU", "GPU"):
                raise AssertionError(probe)
            if not probe["devices"]:
                raise AssertionError(probe)

            mesh = session.ok(session.request("inspect.mesh", {"name": "RpcCube"}), what="inspect.mesh")
            if mesh["topology"]["is_watertight"] is not True or mesh["topology"]["connected_components"] != 1:
                raise AssertionError(mesh["topology"])
            _expect_close(mesh["metrics"]["signed_volume"], 8.0, "rpc volume")
            _expect_close(mesh["metrics"]["surface_area"], 24.0, "rpc area")
            if mesh["issues"] != [] or mesh["shading"]["materials"] != ["RpcMat"]:
                raise AssertionError(mesh)
            _expect_close(mesh["metrics"]["bounds_world"]["center"], [2.0, -1.0, 0.5], "rpc mesh center")

            scene = session.ok(session.request("inspect.scene", {}), what="inspect.scene")
            if scene["counts_by_type"] != {"MESH": 1}:
                raise AssertionError(scene["counts_by_type"])
            if scene["totals"]["mesh_objects"] != 1 or scene["totals"]["vertices"] != 8 or scene["totals"]["triangles"] != 12:
                raise AssertionError(scene["totals"])
            if scene["totals"]["materials"] != 1:
                raise AssertionError(scene["totals"])
            _expect_close(scene["bounds_world"]["min"], [1.0, -2.0, -0.5], "rpc scene min")
            _expect_close(scene["bounds_world"]["max"], [3.0, 0.0, 1.5], "rpc scene max")
            if scene["issues"] != []:
                raise AssertionError(scene["issues"])
            if [item["name"] for item in scene["meshes"]] != ["RpcCube"]:
                raise AssertionError(scene["meshes"])

            baked = session.ok(
                session.request(
                    "bake.pbr",
                    {
                        "target": "RpcCube",
                        "output_dir": bake_dir,
                        "maps": ["base_color", "roughness", "metallic", "normal", "ao"],
                        "width": 64,
                        "height": 64,
                        "samples": 4,
                        "margin": 2,
                        "pack_orm": True,
                    },
                ),
                what="bake.pbr",
            )
            if baked.get("target") != "RpcCube" or baked.get("resolution") != [64, 64]:
                raise AssertionError(baked)
            bake_summary = assert_self_bake_pngs(baked["maps"], baked["orm"])

            viewed = session.ok(
                session.request(
                    "render.view",
                    {"filepath": view_path, "resolution": [96, 96], "samples": 4},
                ),
                what="render.view",
            )
            view_info = viewed["view"]
            if view_info["filepath"] != os.path.abspath(view_path) or view_info["width"] != 96 or view_info["height"] != 96:
                raise AssertionError(view_info)
            _expect_close(viewed["bounds_world"]["center"], [2.0, -1.0, 0.5], "rpc view center")
            view_detail = assert_subject_visible(view_info["filepath"], 96, 96, require_red=False)

            multi = session.ok(
                session.request(
                    "render.multiview",
                    {
                        "output_dir": multi_dir,
                        "views": [
                            "front",
                            "right",
                            "top",
                            {"name": "hero", "azimuth_deg": 45, "elevation_deg": 20},
                        ],
                        "resolution": [96, 96],
                        "samples": 4,
                        "contact_sheet": True,
                        "contact_sheet_cols": 2,
                    },
                ),
                what="render.multiview",
            )
            if [item["name"] for item in multi["views"]] != ["front", "right", "top", "hero"]:
                raise AssertionError(multi["views"])
            for item in multi["views"]:
                assert_subject_visible(item["filepath"], 96, 96, require_red=False)
            sheet_side = 2 * 96 + 3 * 8
            if not multi.get("contact_sheet"):
                raise AssertionError(multi)
            assert_subject_visible(multi["contact_sheet"], sheet_side, sheet_side, require_red=False)

            missing_mesh = session.error(session.request("inspect.mesh", {}), ERR_INVALID_PARAMS, what="missing mesh name")
            if "name" not in missing_mesh["message"]:
                raise AssertionError(missing_mesh)
            missing_target = session.error(
                session.request("bake.pbr", {"output_dir": bake_dir}),
                ERR_INVALID_PARAMS,
                what="missing bake target",
            )
            if "target" not in missing_target["message"]:
                raise AssertionError(missing_target)

        elapsed = time.monotonic() - started
        _pass(
            "test_worker_phase4_rpc",
            elapsed,
            f"probe {probe['selected_device']}, inspect vol 8, {bake_summary}, "
            f"view {view_detail}, contact sheet {sheet_side}x{sheet_side}, "
            f"missing name/target -> {ERR_INVALID_PARAMS}",
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder Phase 4 end-to-end tests.")
    parser.add_argument("blinder_bin", help="Path to the built blinder executable.")
    args = parser.parse_args()

    blinder_bin = os.path.abspath(args.blinder_bin)
    if not os.path.isfile(blinder_bin):
        print(f"Error: blinder executable not found: {blinder_bin}", file=sys.stderr)
        return 2
    if not os.access(blinder_bin, os.X_OK):
        print(f"Error: blinder executable is not executable: {blinder_bin}", file=sys.stderr)
        return 2

    test_render_device_probe_and_configure(blinder_bin)
    test_mesh_and_scene_inspection(blinder_bin)
    test_synchronous_pbr_baking(blinder_bin)
    test_multiview_diagnostic_renders(blinder_bin)
    test_worker_phase4_rpc(blinder_bin)
    print("All Blinder Phase 4 tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
