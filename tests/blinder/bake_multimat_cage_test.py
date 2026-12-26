#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for multi-material high-to-low baking, auto-cages, and ray-coverage QA.

Usage:
    python3 tests/blinder/bake_multimat_cage_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from typing import Any


MARKER = "BLINDER_BAKE_WS3_JSON:"


def run_blinder(
    blinder_bin: str, args: list[str], timeout: int = 600
) -> tuple[subprocess.CompletedProcess[str], float]:
    start = time.monotonic()
    proc = subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)
    return proc, time.monotonic() - start


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 600) -> tuple[dict[str, Any], float]:
    tmp = tempfile.mkdtemp(prefix="blinder_ws3_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(f"OUTDIR = {tmp!r}\n" + textwrap.dedent(source).lstrip("\n"))
        proc, elapsed = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}) in {elapsed:.3f}s:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout), elapsed
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "240"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._id = 0

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        req: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            req["params"] = params
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps(req) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise AssertionError(f"EOF waiting for {method}. STDERR:\n{stderr}")
        resp = json.loads(line)
        assert resp.get("id") == self._id, resp
        return resp

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, resp
        res = resp["result"]
        assert res.get("isError") is False, f"Tool {name} failed: {res['content'][0]['text']}"
        return json.loads(res["content"][0]["text"])

    def close(self) -> int:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        self.proc.wait(timeout=30)
        return int(self.proc.returncode or 0)

    def force_close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)


CORE_SCRIPT = r'''
import json
import math
import os
import numpy as np
import blinder

MARKER = "BLINDER_BAKE_WS3_JSON:"

def load_rgb(path):
    img = blinder.data.images.load(path, check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return buf.reshape((h, w, 4))[:, :, :3].copy()
    finally:
        blinder.data.images.remove(img)

def make_full_uv_two_slot_mesh(name, mat0, mat1, gap_x=0.6):
    """Two side-by-side quads in one mesh, BOTH mapped to full [0, 1] x [0, 1] UV space."""
    mesh = blinder.data.meshes.new(name + "_Mesh")
    verts = [
        (-1.0 - gap_x, -0.5, 0.0),
        (-gap_x, -0.5, 0.0),
        (-gap_x, 0.5, 0.0),
        (-1.0 - gap_x, 0.5, 0.0),
        (gap_x, -0.5, 0.0),
        (1.0 + gap_x, -0.5, 0.0),
        (1.0 + gap_x, 0.5, 0.0),
        (gap_x, 0.5, 0.0),
    ]
    faces = [(0, 1, 2, 3), (4, 5, 6, 7)]
    mesh.from_pydata(verts, [], faces)
    uv = mesh.uv_layers.new(name="UVMap")
    for idx, co in enumerate([(0, 0), (1, 0), (1, 1), (0, 1), (0, 0), (1, 0), (1, 1), (0, 1)]):
        uv.data[idx].uv = co
    mesh.materials.append(mat0)
    mesh.materials.append(mat1)
    mesh.polygons[0].material_index = 0
    mesh.polygons[1].material_index = 1
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.collection.objects.link(obj)
    return obj

def make_bumped_patch(name, x0, x1, y0, y1, z_base, bump_fn, mat, nx=8, ny=8):
    mesh = blinder.data.meshes.new(name + "_Mesh")
    verts = []
    for iy in range(ny + 1):
        v = iy / float(ny)
        y = y0 + (y1 - y0) * v
        for ix in range(nx + 1):
            u = ix / float(nx)
            x = x0 + (x1 - x0) * u
            z = z_base + bump_fn(u, v)
            verts.append((x, y, z))
    faces = []
    for iy in range(ny):
        for ix in range(nx):
            a = iy * (nx + 1) + ix
            b = a + 1
            c = a + (nx + 1) + 1
            d = a + (nx + 1)
            faces.append((a, b, c, d))
    mesh.from_pydata(verts, [], faces)
    mesh.materials.append(mat)
    for p in mesh.polygons:
        p.use_smooth = True
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.collection.objects.link(obj)
    return obj

# =========================================================================
# 1. Multi-material high-to-low bake with overlapping [0,1] UVs per slot
# =========================================================================
blinder.clear_scene()
low_skin_mat = blinder.create_pbr_material("BodySkin", base_color=(0.5, 0.5, 0.5))
low_teeth_mat = blinder.create_pbr_material("Teeth", base_color=(0.5, 0.5, 0.5))
low = make_full_uv_two_slot_mesh("DinoLow", low_skin_mat, low_teeth_mat, gap_x=0.6)

high_skin_mat = blinder.create_pbr_material("HighBodySkin", base_color=(0.9, 0.04, 0.04), roughness=0.65, metallic=0.0)
high_teeth_mat = blinder.create_pbr_material("HighTeeth", base_color=(0.96, 0.96, 0.96), roughness=0.15, metallic=0.0)
high_skin = make_bumped_patch(
    "HighSkin", -1.65, -0.55, -0.55, 0.55, 0.01,
    lambda u, v: 0.03 * math.sin(u * math.pi) * math.sin(v * math.pi),
    high_skin_mat,
)
high_teeth = make_bumped_patch(
    "HighTeeth", 0.55, 1.65, -0.55, 0.55, 0.01,
    lambda u, v: 0.025 * math.sin(u * 2.0 * math.pi) * math.sin(v * math.pi),
    high_teeth_mat,
)

multimat_dir = os.path.join(OUTDIR, "multimat")
multimat_res = blinder.bake_pbr(
    low,
    multimat_dir,
    maps=("base_color", "normal", "roughness", "metallic", "ao"),
    width=64,
    height=64,
    samples=2,
    margin=2,
    source_objects=[high_skin, high_teeth],
    pack_orm=True,
    per_material=True,
    auto_cage=True,
    per_material_extrusion={"BodySkin": 0.08, "Teeth": 0.06},
    check_coverage=True,
    device="CPU",
)

assert set(multimat_res["by_material"].keys()) == {"BodySkin", "Teeth"}, multimat_res["by_material"].keys()
skin_bc = load_rgb(multimat_res["by_material"]["BodySkin"]["maps"]["base_color"]["filepath"])
teeth_bc = load_rgb(multimat_res["by_material"]["Teeth"]["maps"]["base_color"]["filepath"])
skin_norm = load_rgb(multimat_res["by_material"]["BodySkin"]["maps"]["normal"]["filepath"])
teeth_norm = load_rgb(multimat_res["by_material"]["Teeth"]["maps"]["normal"]["filepath"])

assert float(skin_bc[:, :, 0].min()) > 0.85, skin_bc.min(axis=(0, 1)).tolist()
assert float(skin_bc[:, :, 1].max()) < 0.35, skin_bc.max(axis=(0, 1)).tolist()
assert float(skin_bc[:, :, 2].max()) < 0.35, skin_bc.max(axis=(0, 1)).tolist()

assert float(teeth_bc[:, :, 0].min()) > 0.90, teeth_bc.min(axis=(0, 1)).tolist()
assert float(teeth_bc[:, :, 1].min()) > 0.90, teeth_bc.min(axis=(0, 1)).tolist()
assert float(teeth_bc[:, :, 2].min()) > 0.90, teeth_bc.min(axis=(0, 1)).tolist()

assert float(np.abs(skin_norm - teeth_norm).mean()) > 0.01, "Expected distinct per-slot normal maps"
assert os.path.isfile(multimat_res["by_material"]["BodySkin"]["orm"]["filepath"])
assert os.path.isfile(multimat_res["by_material"]["Teeth"]["orm"]["filepath"])
assert multimat_res["coverage"]["hit_rate"] >= 0.95, multimat_res["coverage"]
assert multimat_res["coverage"]["valid_normal_ratio"] >= 0.95, multimat_res["coverage"]
assert multimat_res["coverage"]["unbaked_uv_texel_ratio"] <= 0.05, multimat_res["coverage"]

# Subset bake of a single slot on a multi-material mesh (per_material=False, material_slots=["Teeth"])
subset_res = blinder.bake_pbr(
    low,
    os.path.join(OUTDIR, "subset"),
    maps=("base_color",),
    width=32,
    height=32,
    samples=1,
    margin=1,
    source_objects=[high_skin, high_teeth],
    material_slots=["Teeth"],
    cage_extrusion=0.08,
    device="CPU",
)
assert list(subset_res["by_material"].keys()) == ["Teeth"], subset_res["by_material"].keys()
subset_bc = load_rgb(subset_res["by_material"]["Teeth"]["maps"]["base_color"]["filepath"])
assert float(subset_bc.min()) > 0.90, subset_bc.min(axis=(0, 1)).tolist()

# Verify zero __blinder* leftovers after auto_cage + per-material bakes
leftovers = [
    n for n in list(blinder.data.objects.keys()) + list(blinder.data.materials.keys()) + list(blinder.data.images.keys())
    if n.startswith("__blinder")
]
assert leftovers == [], leftovers

# Shared Material datablock across 2 slots (must still isolate slots cleanly & restore shared pointer)
shared_mat = blinder.create_pbr_material("SharedLowMat", base_color=(0.5, 0.5, 0.5))
low.data.materials[0] = shared_mat
low.data.materials[1] = shared_mat
shared_res = blinder.bake_pbr(
    low,
    os.path.join(OUTDIR, "shared"),
    maps=("base_color",),
    width=32,
    height=32,
    samples=1,
    margin=1,
    source_objects=[high_skin, high_teeth],
    per_material=True,
    cage_extrusion=0.08,
    device="CPU",
)
assert len(shared_res["by_material"]) == 2, shared_res["by_material"].keys()
shared_entries = list(shared_res["by_material"].values())
s0_bc = load_rgb(shared_entries[0]["maps"]["base_color"]["filepath"])
s1_bc = load_rgb(shared_entries[1]["maps"]["base_color"]["filepath"])
assert float(s0_bc[:, :, 0].min()) > 0.85 and float(s0_bc[:, :, 1].max()) < 0.35
assert float(s1_bc.min()) > 0.90
assert low.data.materials[0] == shared_mat and low.data.materials[1] == shared_mat
leftovers_shared = [
    n for n in list(blinder.data.objects.keys()) + list(blinder.data.materials.keys())
    if n.startswith("__blinder")
]
assert leftovers_shared == [], leftovers_shared

# =========================================================================
# 2. Tight opposing-surface cage self-intersection clamping test
# =========================================================================
blinder.clear_scene()
jaw_mesh = blinder.data.meshes.new("OpposingJaws_Mesh")
# Upper and lower opposing curved arches separated by 0.04 at the bite center, extruded outward toward each other.
nx, ny = 8, 4
j_verts = []
j_faces = []
# Lower arch (normals facing +Z, upward toward upper arch)
for iy in range(ny + 1):
    y = -0.3 + 0.6 * (iy / float(ny))
    for ix in range(nx + 1):
        x = -0.5 + 1.0 * (ix / float(nx))
        z = -0.02 - 0.12 * (x * x)
        j_verts.append((x, y, z))
for iy in range(ny):
    for ix in range(nx):
        a = iy * (nx + 1) + ix
        b = a + 1
        c = a + (nx + 1) + 1
        d = a + (nx + 1)
        j_faces.append((a, b, c, d))

# Upper arch (normals facing -Z, downward toward lower arch)
base_idx = len(j_verts)
for iy in range(ny + 1):
    y = -0.3 + 0.6 * (iy / float(ny))
    for ix in range(nx + 1):
        x = -0.5 + 1.0 * (ix / float(nx))
        z = 0.02 + 0.12 * (x * x)
        j_verts.append((x, y, z))
for iy in range(ny):
    for ix in range(nx):
        a = base_idx + iy * (nx + 1) + ix
        b = a + 1
        c = a + (nx + 1) + 1
        d = a + (nx + 1)
        # Reversed winding so normals point -Z (directly opposing lower arch)
        j_faces.append((a, d, c, b))

jaw_mesh.from_pydata(j_verts, [], j_faces)
mat_lower = blinder.create_pbr_material("LowerJaw", base_color=(0.7, 0.2, 0.2))
mat_upper = blinder.create_pbr_material("UpperTeeth", base_color=(0.95, 0.95, 0.95))
jaw_mesh.materials.append(mat_lower)
jaw_mesh.materials.append(mat_upper)
half_faces = len(j_faces) // 2
for idx, p in enumerate(jaw_mesh.polygons):
    p.material_index = 0 if idx < half_faces else 1

jaws = blinder.data.objects.new("OpposingJaws", jaw_mesh)
blinder.context.collection.objects.link(jaws)

cage_diag = blinder.generate_bake_cage(
    jaws,
    extrusion=0.08,
    clamp_self_intersections=True,
    name="OpposingJaws_Cage",
)
cage_obj = blinder.data.objects[cage_diag["cage_object"]]
assert cage_diag["vertex_count"] == len(jaws.data.vertices), cage_diag
assert cage_diag["face_count"] == len(jaws.data.polygons), cage_diag
assert [tuple(p.vertices) for p in cage_obj.data.polygons] == [tuple(p.vertices) for p in jaws.data.polygons]
assert cage_diag["self_intersections_before"] > 0, cage_diag
assert cage_diag["self_intersections_after"] == 0, cage_diag
assert cage_diag["clamped_vertices"] > 0, cage_diag
assert cage_diag["extrusion_min"] < 0.025, cage_diag

# Per-material auto extrusion test
auto_cage_diag = blinder.generate_bake_cage(
    jaws,
    extrusion=None,
    per_material_extrusion={"UpperTeeth": 0.004},
    clamp_self_intersections=True,
    name="OpposingJaws_AutoCage",
)
assert auto_cage_diag["self_intersections_after"] == 0, auto_cage_diag
assert auto_cage_diag["by_material"]["UpperTeeth"]["extrusion_max"] <= 0.004 + 1e-5, auto_cage_diag

# Closed 3D opposing tooth/jaw boxes: inner gap clamped, outer faces retain full extrusion
lower_box = blinder.create_cube("LowerBox", size=0.4, location=(0.0, 0.0, -0.22))
upper_box = blinder.create_cube("UpperBox", size=0.4, location=(0.0, 0.0, 0.22))
closed_jaws = blinder.join([lower_box, upper_box])
closed_diag = blinder.generate_bake_cage(
    closed_jaws,
    extrusion=0.08,
    clamp_self_intersections=True,
    name="ClosedJaws_Cage",
)
assert closed_diag["vertex_count"] == len(closed_jaws.data.vertices), closed_diag
assert closed_diag["face_count"] == len(closed_jaws.data.polygons), closed_diag
assert closed_diag["self_intersections_before"] > 0, closed_diag
assert closed_diag["self_intersections_after"] == 0, closed_diag
assert closed_diag["clamped_vertices"] > 0, closed_diag
assert closed_diag["extrusion_min"] < 0.025 and closed_diag["extrusion_max"] > closed_diag["extrusion_min"] * 2.0, closed_diag

# =========================================================================
# 3. Ray coverage & miss detection diagnostics
# =========================================================================
blinder.clear_scene()
cov_low = blinder.create_plane("CovLow", size=2.0)
cov_high = blinder.create_plane("CovHigh", size=2.1, location=(0.0, 0.0, 0.05))
blinder.assign_material(cov_low, blinder.create_pbr_material("CovLowMat"))
blinder.assign_material(cov_high, blinder.create_pbr_material("CovHighMat", base_color=(0.3, 0.7, 0.4)))

good_bake = blinder.bake_pbr(
    cov_low,
    os.path.join(OUTDIR, "cov_good"),
    maps=("normal", "base_color"),
    width=32,
    height=32,
    samples=1,
    margin=0,
    source_objects=[cov_high],
    cage_extrusion=0.15,
    max_ray_distance=0.3,
    check_coverage=True,
    device="CPU",
)
assert good_bake["coverage"]["hit_rate"] >= 0.95, good_bake["coverage"]
assert good_bake["coverage"]["miss_count"] == 0, good_bake["coverage"]
assert good_bake["coverage"]["valid_normal_ratio"] >= 0.95, good_bake["coverage"]
assert good_bake["coverage"]["unbaked_uv_texel_ratio"] <= 0.05, good_bake["coverage"]
assert good_bake["coverage"]["hit_distance_p50"] is not None and good_bake["coverage"]["hit_distance_p50"] > 0.05
assert good_bake.get("diagnostic") and os.path.isfile(good_bake["diagnostic"]["filepath"]), good_bake.get("diagnostic")
assert os.path.isfile(good_bake["diagnostic"]["report"]), good_bake["diagnostic"]
assert good_bake["coverage"]["heatmap"] == good_bake["diagnostic"]["filepath"], good_bake["coverage"]

# Deliberately too-small max_ray_distance -> misses!
miss_bake = blinder.bake_pbr(
    cov_low,
    os.path.join(OUTDIR, "cov_miss"),
    maps=("normal",),
    width=32,
    height=32,
    samples=1,
    margin=0,
    source_objects=[cov_high],
    cage_extrusion=0.15,
    max_ray_distance=0.01,
    check_coverage=True,
    device="CPU",
)
assert miss_bake["coverage"]["hit_rate"] < 0.5, miss_bake["coverage"]
assert miss_bake["coverage"]["miss_count"] > 0, miss_bake["coverage"]
assert miss_bake["coverage"]["unbaked_uv_texel_ratio"] > 0.5, miss_bake["coverage"]
assert miss_bake["diagnostic"]["miss_count"] > 0, miss_bake["diagnostic"]

# Offset source completely out of range
far_high = blinder.create_plane("FarHigh", size=1.0, location=(10.0, 10.0, 5.0))
far_cov = blinder.analyze_bake_coverage(cov_low, [far_high], cage_extrusion=0.1)
assert far_cov["hit_rate"] == 0.0 and far_cov["miss_count"] == far_cov["total_samples"] > 0, far_cov

# UDIM bake writes one map per occupied tile and a <UDIM> token path.
blinder.clear_scene()
udim_low = blinder.create_cube("UdimLow", size=2.0)
udim_high = blinder.create_cube("UdimHigh", size=2.1)
blinder.assign_material(udim_low, blinder.create_pbr_material("UdimLowMat"))
blinder.assign_material(udim_high, blinder.create_pbr_material("UdimHighMat", base_color=(0.2, 0.4, 0.8)))
udim_layer = udim_low.data.uv_layers.active
half = len(udim_low.data.polygons) // 2
for poly in udim_low.data.polygons:
    if poly.index < half:
        continue
    for loop_index in poly.loop_indices:
        u, v = udim_layer.data[loop_index].uv
        udim_layer.data[loop_index].uv = (float(u) + 1.0, float(v))
udim_bake = blinder.bake_pbr(
    udim_low,
    os.path.join(OUTDIR, "udim"),
    maps=("base_color",),
    width=32,
    height=32,
    samples=1,
    margin=0,
    source_objects=[udim_high],
    cage_extrusion=0.15,
    max_ray_distance=0.3,
    check_coverage=True,
    device="CPU",
)
assert udim_bake.get("udim") and udim_bake["udim"]["token"] == "<UDIM>", udim_bake.get("udim")
assert set(udim_bake["udim"]["tiles"]) == {1001, 1002}, udim_bake["udim"]
udim_files = udim_bake["udim"]["files"]["base_color"]
assert os.path.isfile(udim_files["1001"]) and os.path.isfile(udim_files["1002"]), udim_files
assert "<UDIM>" in udim_bake["maps"]["base_color"]["filepath"], udim_bake["maps"]["base_color"]

# =========================================================================
# 4. source_map isolation prevents neighboring high-poly source bleed
# =========================================================================
blinder.clear_scene()
m_jaw_low = blinder.create_pbr_material("JawSkin")
m_tooth_low = blinder.create_pbr_material("Teeth")
bleed_low = make_full_uv_two_slot_mesh("BleedLow", m_jaw_low, m_tooth_low, gap_x=0.05)

# HighJaw is bright green AND overhangs directly in front of Teeth (z = +0.06 > HighTeeth z = +0.02)!
m_high_jaw = blinder.create_pbr_material("HighJawGreen", base_color=(0.04, 0.85, 0.08))
m_high_tooth = blinder.create_pbr_material("HighToothIvory", base_color=(0.95, 0.92, 0.82))
high_jaw = blinder.create_plane("HighJaw", size=2.4, location=(0.0, 0.0, 0.06))
blinder.assign_material(high_jaw, m_high_jaw)
high_tooth = blinder.create_plane("HighTooth", size=1.2, location=(0.55, 0.0, 0.02))
blinder.assign_material(high_tooth, m_high_tooth)

# Without source_map: Teeth rays hit overhanging green HighJaw first -> bleed!
unmapped_res = blinder.bake_pbr(
    bleed_low,
    os.path.join(OUTDIR, "bleed_unmapped"),
    maps=("base_color",),
    width=32,
    height=32,
    samples=1,
    margin=1,
    source_objects=[high_jaw, high_tooth],
    cage_extrusion=0.12,
    per_material=True,
    device="CPU",
)
unmapped_tooth_bc = load_rgb(unmapped_res["by_material"]["Teeth"]["maps"]["base_color"]["filepath"])
assert float(unmapped_tooth_bc[:, :, 1].mean()) > float(unmapped_tooth_bc[:, :, 0].mean()) + 0.3, (
    "Control setup should show green overhang bleed without source_map"
)

# With source_map: Teeth ONLY raycasts HighTooth -> clean ivory, ZERO green bleed!
mapped_res = blinder.bake_pbr(
    bleed_low,
    os.path.join(OUTDIR, "bleed_mapped"),
    maps=("base_color",),
    width=32,
    height=32,
    samples=1,
    margin=1,
    source_map={"JawSkin": [high_jaw], "Teeth": [high_tooth]},
    cage_extrusion=0.12,
    per_material=True,
    check_coverage=True,
    device="CPU",
)
mapped_jaw_bc = load_rgb(mapped_res["by_material"]["JawSkin"]["maps"]["base_color"]["filepath"])
mapped_tooth_bc = load_rgb(mapped_res["by_material"]["Teeth"]["maps"]["base_color"]["filepath"])
assert float(mapped_jaw_bc[:, :, 1].min()) > 0.85 and float(mapped_jaw_bc[:, :, 0].max()) < 0.35
assert float(mapped_tooth_bc[:, :, 0].min()) > 0.90 and float(mapped_tooth_bc[:, :, 2].min()) > 0.85
assert mapped_res["coverage"]["hit_rate"] >= 0.95, mapped_res["coverage"]

# =========================================================================
# 5. bake_material_to_pbr(..., per_material=True) preserves multi-mat slots
# =========================================================================
blinder.clear_scene()
blinder.create_material_preset("wood", "SlotWood")
blinder.create_material_preset("brushed_metal", "SlotMetal")
proc_wood = blinder.data.materials["SlotWood"]
proc_metal = blinder.data.materials["SlotMetal"]
proc_mesh = make_full_uv_two_slot_mesh("MultiProc", proc_wood, proc_metal, gap_x=0.2)

before_inspect = blinder.inspect_material_textures(proc_mesh)
assert before_inspect["portable"] is False and before_inspect["procedural_nodes"] > 0, before_inspect

baked_proc = blinder.bake_material_to_pbr(
    proc_mesh,
    os.path.join(OUTDIR, "proc_multimat"),
    resolution=64,
    samples=2,
    pack_orm=True,
    assign=True,
    per_material=True,
)
assert baked_proc["per_material"] is True
assert set(baked_proc["by_material"].keys()) == {"SlotWood", "SlotMetal"}, baked_proc
assert len(proc_mesh.data.materials) == 2
assert proc_mesh.data.materials[0].name == baked_proc["by_material"]["SlotWood"]["material"]
assert proc_mesh.data.materials[1].name == baked_proc["by_material"]["SlotMetal"]["material"]
assert proc_mesh.data.materials[0] != proc_mesh.data.materials[1]
assert proc_mesh.data.polygons[0].material_index == 0
assert proc_mesh.data.polygons[1].material_index == 1
assert blinder.data.materials.get("SlotWood") is not None
assert blinder.data.materials.get("SlotMetal") is not None

after_inspect = blinder.inspect_material_textures(proc_mesh)
assert after_inspect["portable"] is True, after_inspect
assert after_inspect["procedural_nodes"] == 0, after_inspect
assert len(after_inspect["materials"]) == 2, after_inspect

print(MARKER + json.dumps({
    "multimat_skin_rgb": skin_bc.mean(axis=(0, 1)).round(4).tolist(),
    "multimat_teeth_rgb": teeth_bc.mean(axis=(0, 1)).round(4).tolist(),
    "multimat_hit_rate": multimat_res["coverage"]["hit_rate"],
    "cage_before": cage_diag["self_intersections_before"],
    "cage_after": cage_diag["self_intersections_after"],
    "cage_clamped": cage_diag["clamped_vertices"],
    "good_hit_rate": good_bake["coverage"]["hit_rate"],
    "miss_hit_rate": miss_bake["coverage"]["hit_rate"],
    "miss_unbaked_ratio": miss_bake["coverage"]["unbaked_uv_texel_ratio"],
    "heatmap": good_bake["diagnostic"]["filepath"],
    "udim_tiles": udim_bake["udim"]["tiles"],
    "mapped_tooth_rgb": mapped_tooth_bc.mean(axis=(0, 1)).round(4).tolist(),
    "proc_portable": after_inspect["portable"],
    "proc_materials": [m["name"] for m in after_inspect["materials"]],
}))
'''


def test_core_multimat_cage_and_coverage(blinder_bin: str) -> None:
    payload, elapsed = launch_script(blinder_bin, CORE_SCRIPT)
    assert payload["multimat_hit_rate"] >= 0.95, payload
    assert payload["cage_before"] > 0 and payload["cage_after"] == 0 and payload["cage_clamped"] > 0, payload
    assert payload["good_hit_rate"] >= 0.95, payload
    assert payload["miss_hit_rate"] < 0.5 and payload["miss_unbaked_ratio"] > 0.5, payload
    assert payload["udim_tiles"] == [1001, 1002], payload
    assert payload["heatmap"], payload
    assert payload["proc_portable"] is True and len(payload["proc_materials"]) == 2, payload
    print(
        f"[PASS] test_core_multimat_cage_and_coverage ({elapsed:.3f}s): "
        f"cage {payload['cage_before']}->{payload['cage_after']} (clamped={payload['cage_clamped']}), "
        f"good_hit={payload['good_hit_rate']}, miss_hit={payload['miss_hit_rate']}, "
        f"proc_portable={payload['proc_portable']}"
    )


def test_mcp_multimat_and_cage_tools(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_ws3_mcp_")
    client = McpClient(blinder_bin)
    start = time.monotonic()
    try:
        client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "ws3", "version": "1"},
            },
        )
        client.notify("notifications/initialized")

        tools = client.call("tools/list")["result"]["tools"]
        tool_map = {t["name"]: t for t in tools}

        assert "blinder_bake_cage" in tool_map
        cage_schema = tool_map["blinder_bake_cage"]["inputSchema"]
        assert cage_schema["additionalProperties"] is False
        assert set(cage_schema["properties"]["action"]["enum"]) == {"generate", "analyze_coverage"}

        pbr_props = tool_map["blinder_bake_pbr"]["inputSchema"]["properties"]
        for key in (
            "material_slots",
            "per_material",
            "auto_cage",
            "per_material_extrusion",
            "clamp_self_intersections",
            "source_map",
            "check_coverage",
        ):
            assert key in pbr_props, f"Missing {key} in blinder_bake_pbr schema"

        mat_props = tool_map["blinder_bake_material"]["inputSchema"]["properties"]
        assert "per_material" in mat_props

        # Build a multi-material scene via Python helper and exercise all 3 MCP tools
        setup_code = textwrap.dedent(
            """
            import blinder
            blinder.clear_scene()
            blinder.create_material_preset("wood", "McpSkin")
            blinder.create_material_preset("brushed_metal", "McpTeeth")
            m0 = blinder.data.materials["McpSkin"]
            m1 = blinder.data.materials["McpTeeth"]
            mesh = blinder.data.meshes.new("McpLow_Mesh")
            verts = [
                (-1.2, -0.5, 0.0), (-0.2, -0.5, 0.0), (-0.2, 0.5, 0.0), (-1.2, 0.5, 0.0),
                (0.2, -0.5, 0.0), (1.2, -0.5, 0.0), (1.2, 0.5, 0.0), (0.2, 0.5, 0.0),
            ]
            mesh.from_pydata(verts, [], [(0, 1, 2, 3), (4, 5, 6, 7)])
            uv = mesh.uv_layers.new(name="UVMap")
            for i, c in enumerate([(0,0),(1,0),(1,1),(0,1),(0,0),(1,0),(1,1),(0,1)]):
                uv.data[i].uv = c
            mesh.materials.append(m0)
            mesh.materials.append(m1)
            mesh.polygons[0].material_index = 0
            mesh.polygons[1].material_index = 1
            low = blinder.data.objects.new("McpLow", mesh)
            blinder.context.collection.objects.link(low)

            h0 = blinder.create_plane("McpHigh0", size=1.1, location=(-0.7, 0.0, 0.03))
            blinder.assign_material(h0, blinder.create_pbr_material("H0Mat", base_color=(0.85, 0.1, 0.1)))
            h1 = blinder.create_plane("McpHigh1", size=1.1, location=(0.7, 0.0, 0.03))
            blinder.assign_material(h1, blinder.create_pbr_material("H1Mat", base_color=(0.95, 0.95, 0.95)))
            """
        )
        client.tool("blinder_run_python", {"code": setup_code})

        # 1) blinder_bake_cage generate
        cage_res = client.tool(
            "blinder_bake_cage",
            {
                "action": "generate",
                "target": "McpLow",
                "per_material_extrusion": {"McpSkin": 0.08, "McpTeeth": 0.05},
                "clamp_self_intersections": True,
                "name": "McpLow_Cage",
            },
        )
        assert cage_res["cage_object"] == "McpLow_Cage", cage_res
        assert cage_res["vertex_count"] == 8 and cage_res["face_count"] == 2, cage_res
        assert cage_res["self_intersections_after"] == 0, cage_res

        # 2) blinder_bake_cage analyze_coverage
        cov_res = client.tool(
            "blinder_bake_cage",
            {
                "action": "analyze_coverage",
                "target": "McpLow",
                "cage_object": "McpLow_Cage",
                "source_map": {"McpSkin": ["McpHigh0"], "McpTeeth": ["McpHigh1"]},
            },
        )
        assert cov_res["hit_rate"] >= 0.95, cov_res
        assert set(cov_res["by_material"].keys()) == {"McpSkin", "McpTeeth"}, cov_res

        # 3) blinder_bake_pbr with per_material, auto_cage, source_map, check_coverage
        pbr_res = client.tool(
            "blinder_bake_pbr",
            {
                "target": "McpLow",
                "output_dir": os.path.join(tmp, "mcp_pbr"),
                "maps": ["base_color", "normal"],
                "width": 32,
                "height": 32,
                "samples": 1,
                "margin": 1,
                "per_material": True,
                "auto_cage": True,
                "per_material_extrusion": {"McpSkin": 0.08, "McpTeeth": 0.06},
                "source_map": {"McpSkin": ["McpHigh0"], "McpTeeth": ["McpHigh1"]},
                "check_coverage": True,
                "device": "CPU",
            },
        )
        assert set(pbr_res["by_material"].keys()) == {"McpSkin", "McpTeeth"}, pbr_res
        assert pbr_res["cage"]["vertex_count"] == 8, pbr_res["cage"]
        assert pbr_res["coverage"]["hit_rate"] >= 0.95, pbr_res["coverage"]
        assert pbr_res["coverage"]["valid_normal_ratio"] >= 0.95, pbr_res["coverage"]

        # 4) blinder_bake_material with per_material=True
        mat_res = client.tool(
            "blinder_bake_material",
            {
                "action": "bake_material",
                "target": "McpLow",
                "output_dir": os.path.join(tmp, "mcp_mat"),
                "resolution": 32,
                "samples": 1,
                "pack_orm": True,
                "assign": True,
                "per_material": True,
            },
        )
        assert mat_res["per_material"] is True, mat_res
        assert set(mat_res["by_material"].keys()) == {"McpSkin", "McpTeeth"}, mat_res
        inspected = client.tool("blinder_bake_material", {"action": "inspect", "target": "McpLow"})
        assert inspected["portable"] is True and len(inspected["materials"]) == 2, inspected

        assert client.close() == 0
        elapsed = time.monotonic() - start
        print(
            f"[PASS] test_mcp_multimat_and_cage_tools ({elapsed:.3f}s): "
            f"cage + coverage={cov_res['hit_rate']} + per_material pbr & material portable"
        )
    finally:
        client.force_close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder multi-material bake & cage tests.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    blinder_bin = os.path.abspath(args.blinder_bin)
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 2
    test_core_multimat_cage_and_coverage(blinder_bin)
    test_mcp_multimat_and_cage_tools(blinder_bin)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
