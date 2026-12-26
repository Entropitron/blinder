#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""blinder_uv_pipeline: box cube, texel density, weighted region, GLB and USDZ UVs.

Usage:
    python3 tests/blinder/uv_pipeline_test.py /path/to/blinder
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


MARKER = "BLINDER_UV_PIPELINE_JSON:"

# The Blender script. __OUT__ and __MARKER__ are replaced before it runs.
_SCRIPT = """
    import json
    import os

    import blinder
    import numpy as np
    from blinder.api import create_cube
    from blinder.export import export_asset
    from blinder.meshtools.uvpipe import uv_pipeline
    from blinder.production import TOOLS

    OUT = __OUT__
    MARKER = __MARKER__
    SCALE = {"mode": "texel_density", "texel_per_m": 64, "resolution": 1024}
    PACK = {"margin_px": 0, "rotate": False, "to_bounds": True}
    TEXTURE = 1024.0
    WEIGHT = {
        "mode": "texel_density",
        "texel_per_m": 64,
        "resolution": 1024,
        "weights": [{
            "region": {"volume": {"half_space": {"point": [0.0, 0.0, 0.0], "normal": [0.0, 0.0, -1.0]}}},
            "factor": 2.0,
        }],
    }

    assert "blinder_uv_pipeline" in TOOLS, sorted(TOOLS)
    assert "blinder_retopo" in TOOLS, sorted(TOOLS)
    assert TOOLS["blinder_uv_pipeline"].method == "meshtools.uv_pipeline"
    assert TOOLS["blinder_retopo"].method == "meshtools.retopo"

    blinder.ops.wm.read_factory_settings(use_empty=True)

    def uv_bytes(obj):
        mesh = obj.data
        layer = mesh.uv_layers.active
        arr = np.empty(len(mesh.loops) * 2, dtype=np.float32)
        layer.data.foreach_get("uv", arr)
        seams = tuple(bool(edge.use_seam) for edge in mesh.edges)
        names = tuple(uv.name for uv in mesh.uv_layers)
        return arr.tobytes(), layer.name, seams, names

    def polygon_area(coords):
        total = 0.0
        x0, y0 = coords[0]
        for index in range(1, len(coords) - 1):
            x1, y1 = coords[index]
            x2, y2 = coords[index + 1]
            total += (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
        return abs(total) * 0.5

    def chart_area(obj):
        mesh = obj.data
        uv = mesh.uv_layers.active.data
        total = 0.0
        for poly in mesh.polygons:
            coords = [(float(uv[li].uv.x), float(uv[li].uv.y)) for li in poly.loop_indices]
            total += polygon_area(coords)
        return total

    def face_density_ratio(obj, texture_size):
        mesh = obj.data
        uv = mesh.uv_layers.active.data
        top = []
        rest = []
        for poly in mesh.polygons:
            coords = [(float(uv[li].uv.x), float(uv[li].uv.y)) for li in poly.loop_indices]
            area = polygon_area(coords)
            world = float(poly.area)
            assert world > 0.0 and area > 0.0, (world, area)
            density = texture_size * (area / world) ** 0.5
            zs = [float(mesh.vertices[int(index)].co.z) for index in poly.vertices]
            if min(zs) >= 0.0:
                top.append(density)
            else:
                rest.append(density)
        assert len(top) == 1 and len(rest) == 5, (len(top), len(rest))
        return (sum(top) / len(top)) / (sum(rest) / len(rest))

    def loops(obj):
        mesh = obj.data
        layer = mesh.uv_layers.active
        assert layer is not None, [uv.name for uv in mesh.uv_layers]
        found = []
        for poly in mesh.polygons:
            for li in poly.loop_indices:
                co = obj.matrix_world @ mesh.vertices[mesh.loops[li].vertex_index].co
                u, v = layer.data[li].uv
                found.append((float(co.x), float(co.y), float(co.z), float(u), float(v)))
        return found

    def max_uv_delta(before, after):
        used = [False] * len(after)
        worst = 0.0
        unmatched = 0
        for x, y, z, u, v in before:
            best_i = None
            best = 1e9
            for index, (ax, ay, az, au, av) in enumerate(after):
                if used[index]:
                    continue
                if max(abs(x - ax), abs(y - ay), abs(z - az)) > 1e-4:
                    continue
                delta = max(abs(u - au), abs(v - av))
                if delta < best:
                    best = delta
                    best_i = index
            if best_i is None:
                unmatched += 1
                continue
            used[best_i] = True
            worst = max(worst, best)
        assert unmatched == 0, (unmatched, len(before), len(after))
        return worst

    missing = uv_pipeline(object="MissingCube")
    assert missing["ok"] is False and missing["error"]["code"] == "OBJECT_NOT_FOUND", missing

    cube = create_cube("Cube", size=2.0)
    bad = uv_pipeline(object="Cube", nope=True)
    assert bad["ok"] is False and bad["error"]["code"] == "INVALID_PARAM", bad
    assert "nope" in bad["error"]["message"], bad
    planar = uv_pipeline(
        object="Cube",
        seams={"strategy": "projection", "projection": [{"kind": "planar"}]},
    )
    assert planar["ok"] is False and planar["error"]["code"] == "INVALID_PARAM", planar
    assert "planar" in planar["error"]["message"] and "box" in planar["error"]["message"], planar

    dry = create_cube("DryCube", size=2.0)
    dry_before = uv_bytes(dry)
    dry_report = uv_pipeline(
        object="DryCube",
        preset="box",
        scale=SCALE,
        pack=PACK,
        dry_run=True,
        verify={"max_stretch": 1.05, "max_density_variation": 0.01},
    )
    assert dry_report["ok"] is True and dry_report["committed"] is False, dry_report
    assert dry_report["layer"] == "UVMap", dry_report
    assert dry_report["uv"]["islands"] == 6, dry_report["uv"]
    assert uv_bytes(dry) == dry_before

    uniform = create_cube("UniformCube", size=2.0)
    uniform_report = uv_pipeline(object="UniformCube", preset="box", scale={"mode": "uniform"}, pack=PACK)
    assert uniform_report["ok"] is True, uniform_report
    assert "average_islands_scale" in uniform_report["actions"], uniform_report["actions"]
    assert "texel_density" not in uniform_report["actions"], uniform_report["actions"]
    assert uniform_report["layer"] == "UVMap"
    assert uniform_report["uv"]["islands"] == 6, uniform_report["uv"]
    assert uniform_report["uv"]["texel_density"]["cv"] < 0.01, uniform_report["uv"]["texel_density"]
    assert abs(uniform_report["uv"]["stretch"]["mean"] - 1.0) <= 0.02, uniform_report["uv"]["stretch"]

    angle = create_cube("AngleCube", size=2.0)
    angle_report = uv_pipeline(object="AngleCube", preset="angle", scale=SCALE, pack=PACK)
    assert angle_report["ok"] is True, angle_report
    assert "smart_project" in angle_report["actions"], angle_report["actions"]
    assert angle_report["layer"] == "UVMap"
    assert angle_report["uv"]["islands"] == 6, angle_report["uv"]
    assert angle_report["uv"]["texel_density"]["cv"] < 0.01, angle_report["uv"]["texel_density"]

    named = create_cube("Named", size=2.0)
    named_report = uv_pipeline(object="Named", layer="Detail", preset="box", scale=SCALE, pack=PACK)
    assert named_report["ok"] is True, named_report
    named_layers = [uv.name for uv in named.data.uv_layers]
    assert "UVMap" in named_layers and "Detail" in named_layers, named_layers
    assert named.data.uv_layers["UVMap"].name == "UVMap"
    assert named.data.uv_layers.active.name == "Detail"
    assert named_report["layer"] == "Detail"

    proof = uv_pipeline(
        object="Cube",
        preset="box",
        scale=SCALE,
        pack=PACK,
        verify={"max_stretch": 1.05, "max_density_variation": 0.01},
        request_id="uv-cube",
    )
    assert proof["ok"] is True and proof["committed"] is True, proof
    assert proof["request_id"] == "uv-cube"
    assert proof["layer"] == "UVMap"
    assert cube.data.uv_layers.active.name == "UVMap"
    assert [uv.name for uv in cube.data.uv_layers] == ["UVMap"]
    assert "cube_project" in proof["actions"], proof["actions"]
    assert "texel_density" in proof["actions"], proof["actions"]
    assert "pack" in proof["actions"], proof["actions"]
    assert "seams_from_islands" in proof["actions"], proof["actions"]
    uv = proof["uv"]
    assert uv["active"] == "UVMap"
    assert uv["islands"] == 6, uv
    assert abs(uv["stretch"]["mean"] - 1.0) <= 0.02, uv["stretch"]
    assert abs(uv["stretch"]["p95"] - 1.0) <= 0.02, uv["stretch"]
    assert uv["texel_density"]["cv"] < 0.01, uv["texel_density"]
    assert uv["overlap_area_frac"] < 1e-3, uv
    assert proof["verify"]["stretch_ok"] is True and proof["verify"]["density_ok"] is True, proof
    warning_codes = [item["code"] for item in proof["warnings"]]
    assert "TEXEL_DENSITY_UNREACHABLE" not in warning_codes, proof["warnings"]
    assert uv.get("udim_tiles") == [1001], uv
    analytic = chart_area(cube)
    assert analytic > 0.0, analytic
    assert abs(uv["coverage"] - analytic) / analytic <= 0.02, (uv["coverage"], analytic)

    bad_tiles = uv_pipeline(object="Cube", preset="box", pack={"tiles": 0})
    assert bad_tiles["ok"] is False and bad_tiles["error"]["code"] == "INVALID_PARAM", bad_tiles
    assert bad_tiles["error"]["path"] == "pack.tiles", bad_tiles

    udim_cube = create_cube("UdimCube", size=2.0)
    udim_report = uv_pipeline(
        object="UdimCube",
        preset="box",
        pack={"margin_px": 4, "rotate": False, "to_bounds": True, "tiles": {"udim": [1001, 1002]}},
    )
    assert udim_report["ok"] is True, udim_report
    assert "pack_udim" in udim_report["actions"], udim_report["actions"]
    udim_tiles = list(udim_report["uv"].get("udim_tiles") or [])
    assert udim_tiles, udim_report["uv"]
    assert set(udim_tiles) <= {1001, 1002}, udim_tiles
    assert 1002 in udim_tiles, udim_tiles
    udim_layer = udim_cube.data.uv_layers.active
    udim_us = [float(udim_layer.data[i].uv.x) for i in range(len(udim_cube.data.loops))]
    assert min(udim_us) >= -1e-4 and max(udim_us) <= 2.0 + 1e-4, (min(udim_us), max(udim_us))

    weight = create_cube("WeightCube", size=2.0)
    weight_report = uv_pipeline(object="WeightCube", preset="box", scale=WEIGHT, pack=PACK)
    assert weight_report["ok"] is True, weight_report
    assert weight.data.uv_layers.active.name == "UVMap"
    region = weight_report["weighting"]["regions"][0]
    assert region["applied"] is True and region["faces"] == 1, weight_report["weighting"]
    assert region["ratio"] is not None and abs(region["ratio"] - 2.0) / 2.0 <= 0.05, region
    measured_ratio = face_density_ratio(weight, TEXTURE)
    assert abs(measured_ratio - 2.0) / 2.0 <= 0.05, measured_ratio

    before_loops = loops(cube)
    glb = os.path.join(OUT, "cube.glb")
    usdz = os.path.join(OUT, "cube.usdz")
    export_asset(glb, targets=[cube.name], qa_enabled=False, auto_uv=False)
    export_asset(usdz, targets=[cube.name], qa_enabled=False, auto_uv=False)

    def reimport(path):
        blinder.ops.wm.read_factory_settings(use_empty=True)
        imported = blinder.import_asset(path)
        meshes = [item for item in imported if item.type == "MESH" and len(item.data.polygons) > 0]
        assert meshes, [item.name for item in imported]
        return meshes[0]

    glb_mesh = reimport(glb)
    glb_uv_name = glb_mesh.data.uv_layers.active.name
    glb_delta = max_uv_delta(before_loops, loops(glb_mesh))
    assert glb_uv_name == "UVMap", glb_uv_name
    usdz_mesh = reimport(usdz)
    usdz_uv_name = usdz_mesh.data.uv_layers.active.name
    usdz_delta = max_uv_delta(before_loops, loops(usdz_mesh))
    # USD writes the active map as primvar st and reads that name back.
    assert usdz_uv_name in ("UVMap", "st"), usdz_uv_name
    assert glb_delta < 1e-5, glb_delta
    assert usdz_delta < 1e-5, usdz_delta

    print(MARKER + json.dumps({
        "islands": uv["islands"],
        "stretch_mean": uv["stretch"]["mean"],
        "stretch_p95": uv["stretch"]["p95"],
        "density_cv": uv["texel_density"]["cv"],
        "density_mean": uv["texel_density"]["mean"],
        "coverage": uv["coverage"],
        "analytic_coverage": analytic,
        "overlap_area_frac": uv["overlap_area_frac"],
        "active_uv": proof["layer"],
        "weight_ratio": region["ratio"],
        "measured_weight_ratio": measured_ratio,
        "weight_faces": region["faces"],
        "glb_uv_delta": glb_delta,
        "usdz_uv_delta": usdz_delta,
        "glb_uv_name": glb_uv_name,
        "usdz_uv_name": usdz_uv_name,
        "retopo_registered": "blinder_retopo" in TOOLS,
        "uv_registered": "blinder_uv_pipeline" in TOOLS,
        "udim_tiles": udim_tiles,
        "single_tile": uv.get("udim_tiles"),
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
    tmp = tempfile.mkdtemp(prefix="blinder_uv_pipeline_")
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


def test_uv_pipeline(blinder_bin: str) -> None:
    start = time.monotonic()
    out = tempfile.mkdtemp(prefix="blinder_uv_pipeline_out_")
    try:
        result = launch_script(blinder_bin, script_source(out))
    finally:
        shutil.rmtree(out, ignore_errors=True)

    assert result["retopo_registered"] is True and result["uv_registered"] is True, result
    assert result["islands"] == 6, result
    assert abs(result["stretch_mean"] - 1.0) <= 0.02, result
    assert abs(result["stretch_p95"] - 1.0) <= 0.02, result
    assert result["density_cv"] < 0.01, result
    analytic = float(result["analytic_coverage"])
    assert analytic > 0.0, result
    assert abs(float(result["coverage"]) - analytic) / analytic <= 0.02, result
    assert result["overlap_area_frac"] < 1e-3, result
    assert result["active_uv"] == "UVMap", result
    assert result["weight_faces"] == 1, result
    assert abs(result["weight_ratio"] - 2.0) / 2.0 <= 0.05, result
    assert abs(result["measured_weight_ratio"] - 2.0) / 2.0 <= 0.05, result
    assert result["glb_uv_delta"] < 1e-5, result
    assert result["usdz_uv_delta"] < 1e-5, result
    assert result["single_tile"] == [1001], result
    assert 1002 in result["udim_tiles"], result
    elapsed = time.monotonic() - start
    print(
        f"[PASS] test_uv_pipeline ({elapsed:.3f}s): "
        f"islands {result['islands']}, "
        f"stretch mean {result['stretch_mean']:.6f} p95 {result['stretch_p95']:.6f}, "
        f"texel-density cv {result['density_cv']:.6g}, "
        f"coverage {result['coverage']:.6f} analytic {result['analytic_coverage']:.6f}, "
        f"weight ratio {result['weight_ratio']:.6f}, "
        f"GLB uv delta {result['glb_uv_delta']:.3g}, "
        f"USDZ uv delta {result['usdz_uv_delta']:.3g}"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_uv_pipeline(args.blinder)


if __name__ == "__main__":
    main()
