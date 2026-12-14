#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for Workstream 5: uncalibrated ortho profile extraction,
organic profile lofting, anatomical merge, socketed spatial QA, and MCP tools.

Usage:
    python3 tests/blinder/organic_modeling_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import struct
import subprocess
import tempfile
import textwrap
import threading
import zlib
from pathlib import Path
from typing import Any

MARKER = "BLINDER_ORGANIC_JSON:"


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)


def write_rgba_png(path: Path, width: int, height: int, pixels: bytes) -> None:
    """Write an 8-bit RGBA PNG from row-major top-down RGBA bytes."""
    assert len(pixels) == width * height * 4
    rows = bytearray()
    stride = width * 4
    for y in range(height):
        rows.append(0)
        rows.extend(pixels[y * stride : (y + 1) * stride])
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + _png_chunk(b"IDAT", zlib.compress(bytes(rows), 6))
        + _png_chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def _theropod_side_profile(t: float) -> tuple[float, float]:
    """Return normalized (z_bot, z_top) in [0, 1] for an asymmetric theropod-like side silhouette."""
    # t=0: tail tip (high, skinny); t=0.55: deep torso touching z=0; t=0.82: neck; t=0.90: skull crown touching z=1.
    if t < 0.40:
        u = t / 0.40
        z_mid = 0.56 - 0.16 * u
        half_h = 0.03 + 0.27 * (u ** 1.35)
    elif t < 0.72:
        u = (t - 0.40) / 0.32
        z_mid = 0.40 + 0.12 * math.sin(u * math.pi * 0.5)
        half_h = 0.30 + 0.18 * math.sin(u * math.pi)
    elif t < 0.86:
        u = (t - 0.72) / 0.14
        z_mid = 0.52 + 0.26 * u
        half_h = 0.26 - 0.08 * math.sin(u * math.pi)
    else:
        u = (t - 0.86) / 0.14
        z_mid = 0.78 - 0.04 * u
        half_h = 0.23 * math.sqrt(max(0.04, 1.0 - (u * 0.92) ** 2))
    return max(0.0, z_mid - half_h), min(1.0, z_mid + half_h)


def _theropod_top_half_width(t: float) -> float:
    """Return normalized lateral half-width in [0, 0.5] along t in [0, 1]."""
    if t < 0.40:
        u = t / 0.40
        return 0.03 + 0.32 * (u ** 1.3)
    if t < 0.72:
        u = (t - 0.40) / 0.32
        return 0.35 + 0.15 * math.sin(u * math.pi)
    if t < 0.86:
        u = (t - 0.72) / 0.14
        return 0.24 - 0.06 * math.sin(u * math.pi)
    u = (t - 0.86) / 0.14
    return 0.22 * math.sqrt(max(0.05, 1.0 - (u * 0.92) ** 2))


def generate_ortho_fixtures(directory: Path) -> dict[str, str]:
    """Generate realistic uncalibrated ortho reference PNGs (white backdrop + alpha cutout + top + front)."""
    # Side view: 360x200 image, silhouette spans x in [30..329] (300 px), y in [30..149] (120 px)
    # -> ground-truth height/length aspect = 120 / 300 = 0.40 -> at target_length_m=4.0, height = 1.60m!
    sw, sh = 360, 200
    sx0, sx1 = 30, 329
    sy0, sy1 = 30, 149
    side_white = bytearray(sw * sh * 4)
    side_alpha = bytearray(sw * sh * 4)
    for y in range(sh):
        for x in range(sw):
            idx = (y * sw + x) * 4
            inside = False
            if sx0 <= x <= sx1 and sy0 <= y <= sy1:
                t = (x - sx0) / float(sx1 - sx0)
                z_bot, z_top = _theropod_side_profile(t)
                z_norm = (sy1 - y) / float(sy1 - sy0)
                inside = z_bot <= z_norm <= z_top
            if inside:
                side_white[idx : idx + 4] = bytes((48, 72, 42, 255))
                side_alpha[idx : idx + 4] = bytes((55, 88, 48, 255))
            else:
                side_white[idx : idx + 4] = bytes((250, 250, 248, 255))
                side_alpha[idx : idx + 4] = bytes((0, 0, 0, 0))

    side_white_path = directory / "creature_side_white.png"
    side_alpha_path = directory / "creature_side_alpha.png"
    write_rgba_png(side_white_path, sw, sh, bytes(side_white))
    write_rgba_png(side_alpha_path, sw, sh, bytes(side_alpha))

    # Top view: deliberately different resolution (320x160) to verify uncalibrated scaling!
    # Silhouette spans x in [20..299] (280 px), max lateral width = 70 px -> aspect = 70/280 = 0.25
    # -> at target_length_m=4.0, max width = 1.00m!
    tw, th = 320, 160
    tx0, tx1 = 20, 299
    top_max_w = 70.0
    t_cy = th * 0.5
    top_white = bytearray(tw * th * 4)
    for y in range(th):
        for x in range(tw):
            idx = (y * tw + x) * 4
            inside = False
            if tx0 <= x <= tx1:
                t = (x - tx0) / float(tx1 - tx0)
                hw = _theropod_top_half_width(t) * top_max_w
                inside = abs((y + 0.5) - t_cy) <= hw
            if inside:
                top_white[idx : idx + 4] = bytes((45, 65, 40, 255))
            else:
                top_white[idx : idx + 4] = bytes((252, 252, 252, 255))
    top_white_path = directory / "creature_top_white.png"
    write_rgba_png(top_white_path, tw, th, bytes(top_white))

    # Front view: 200x200 image, height = 120 px, width = 75 px -> width/height = 0.625
    # -> at height=1.60m, front width = 1.00m!
    fw, fh = 200, 200
    front_buf = bytearray(fw * fh * 4)
    fcx, fcy = 100.0, 100.0
    frx, fry = 37.5, 60.0
    for y in range(fh):
        for x in range(fw):
            idx = (y * fw + x) * 4
            dx = (x + 0.5 - fcx) / frx
            dy = (y + 0.5 - fcy) / fry
            if dx * dx + dy * dy <= 1.0:
                front_buf[idx : idx + 4] = bytes((50, 70, 50, 255))
            else:
                front_buf[idx : idx + 4] = bytes((248, 248, 248, 255))
    front_path = directory / "creature_front.png"
    write_rgba_png(front_path, fw, fh, bytes(front_buf))

    return {
        "side_white": str(side_white_path),
        "side_alpha": str(side_alpha_path),
        "top_white": str(top_white_path),
        "front": str(front_path),
    }


def run_blinder_script(blinder_bin: str, source: str, env_extra: dict[str, str] | None = None) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_organic_run_")
    try:
        script_path = os.path.join(tmp, "test_script.py")
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(source).lstrip("\n"))
        env = dict(os.environ)
        if env_extra:
            env.update(env_extra)
        proc = subprocess.run(
            [blinder_bin, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=180,
            env=env,
        )
        if proc.returncode != 0:
            raise AssertionError(
                f"Blinder script exited with {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        found = None
        for line in proc.stdout.splitlines():
            if line.startswith(MARKER):
                found = json.loads(line[len(MARKER) :])
        if found is None:
            raise AssertionError(
                f"Missing {MARKER!r} in stdout.\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return found
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class MCPClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._id = 0
        self._stderr: list[str] = []
        assert self.proc.stderr is not None
        self._thread = threading.Thread(target=self._drain, daemon=True)
        self._thread.start()

    def _drain(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self._stderr.append(line)

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self._id += 1
        req: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            req["params"] = params
        self.proc.stdin.write(json.dumps(req) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise AssertionError(f"EOF waiting for {method!r}.\nSTDERR:\n{''.join(self._stderr)}")
        return json.loads(line)

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments})
        assert "result" in resp, resp
        res = resp["result"]
        assert not res.get("isError"), res
        return json.loads(res["content"][0]["text"])

    def close(self) -> int:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        return self.proc.wait(timeout=20)


def test_ortho_extraction_and_profile_loft(blinder_bin: str, fixtures: dict[str, str]) -> None:
    script = f"""
    import json, math
    import bmesh
    import blinder

    fixtures = {json.dumps(fixtures)}

    # 1. White backdrop side + top (dict form)
    prof_dict = blinder.extract_ortho_profiles(
        {{"side": fixtures["side_white"], "top": fixtures["top_white"]}},
        target_length_m=4.0,
        num_stations=24,
    )

    # 2. List form should match dict form identically
    prof_list = blinder.extract_ortho_profiles(
        [
            {{"view": "side", "image": fixtures["side_white"]}},
            {{"view": "top", "image": fixtures["top_white"]}},
        ],
        target_length_m=4.0,
        num_stations=24,
    )

    # 3. Alpha cutout side + top
    prof_alpha = blinder.extract_ortho_profiles(
        {{"side": fixtures["side_alpha"], "top": fixtures["top_white"]}},
        target_length_m=4.0,
        num_stations=24,
    )

    # 4. Side-only fallback & front-calibrated fallback & target_height_m scaling
    prof_side_only = blinder.extract_ortho_profiles(
        {{"side": fixtures["side_white"]}},
        target_length_m=4.0,
        num_stations=16,
    )
    prof_front_cal = blinder.extract_ortho_profiles(
        {{"side": fixtures["side_white"], "front": fixtures["front"]}},
        target_height_m=1.6,
        num_stations=16,
    )
    prof_axis_x = blinder.extract_ortho_profiles(
        {{"side": fixtures["side_white"], "top": fixtures["top_white"]}},
        target_length_m=4.0,
        num_stations=12,
        primary_axis="X",
    )
    prof_explicit_thresh = blinder.extract_ortho_profiles(
        {{"side": fixtures["side_white"]}},
        target_length_m=4.0,
        num_stations=12,
        threshold=0.5,
        invert=True,
    )

    # 5. Profile loft directly from extracted stations
    blinder.clear_scene()
    mat_skin = blinder.create_pbr_material("DinoSkin", base_color=(0.22, 0.32, 0.18))
    loft_res = blinder.create_profile_loft(
        "CreatureBody",
        prof_dict["stations"],
        ring_segments=20,
        cap_ends="rounded",
        smooth_shade=True,
        auto_uv=True,
        material=mat_skin,
    )

    def signed_volume(obj_name):
        obj = blinder.get_object(obj_name)
        bm = bmesh.new()
        try:
            bm.from_mesh(obj.data)
            return float(bm.calc_volume(signed=True))
        finally:
            bm.free()

    body_vol = signed_volume("CreatureBody")

    # 5b. Asymmetric dorsal_z/ventral_z without explicit rz + vertical leg along -Z
    asym_res = blinder.create_profile_loft(
        "AsymSnout",
        [
            {{"center": [0.0, 0.0, 1.0], "rx": 0.25, "dorsal_z": 1.45, "ventral_z": 0.85}},
            {{"center": [0.0, 0.8, 1.0], "rx": 0.18, "dorsal_z": 1.30, "ventral_z": 0.90}},
        ],
        ring_segments=16,
        cap_ends="rounded",
    )
    vert_leg_res = blinder.create_profile_loft(
        "VerticalLeg",
        [
            {{"center": [0.0, 0.0, 1.2], "rx": 0.18, "rz": 0.20}},
            {{"center": [0.0, 0.0, 0.6], "rx": 0.14, "rz": 0.15}},
            {{"center": [0.0, 0.0, 0.0], "rx": 0.11, "rz": 0.12}},
        ],
        ring_segments=16,
        cap_ends="rounded",
    )
    vert_leg_vol = signed_volume("VerticalLeg")

    # 6. Hand-authored curved tail/limb with superellipse, dorsal_crest, ventral_flatten, subdiv, mirror_x
    curved_stations = []
    for i in range(10):
        t = i / 9.0
        angle = t * 0.9
        curved_stations.append({{
            "center": [0.45 + 0.15 * math.sin(angle), -0.8 + t * 1.4, 0.35 + 0.35 * math.cos(angle)],
            "rx": 0.14 * (1.0 - 0.55 * t),
            "rz": 0.16 * (1.0 - 0.50 * t),
            "superellipse": 3.0 if i < 4 else 1.6,
            "dorsal_crest": 0.6,
            "ventral_flatten": 0.5,
            "twist_deg": 15.0 * t,
        }})
    limb_res = blinder.create_profile_loft(
        "CurvedLimbs",
        curved_stations,
        ring_segments=16,
        cap_ends="rounded",
        subdiv_levels=1,
        mirror_x=True,
        auto_uv=True,
    )
    limb_vol = signed_volume("CurvedLimbs")

    flat_res = blinder.create_profile_loft(
        "FlatCapLoft",
        curved_stations[:4],
        ring_segments=12,
        cap_ends="flat",
    )
    open_res = blinder.create_profile_loft(
        "OpenLoft",
        curved_stations[:4],
        ring_segments=12,
        cap_ends="open",
    )

    print({MARKER!r} + json.dumps({{
        "prof_dict": prof_dict,
        "prof_list": prof_list,
        "prof_alpha": prof_alpha,
        "prof_side_only": prof_side_only,
        "prof_front_cal": prof_front_cal,
        "prof_axis_x": prof_axis_x,
        "prof_explicit_thresh": prof_explicit_thresh,
        "loft_res": loft_res,
        "body_vol": body_vol,
        "asym_res": asym_res,
        "vert_leg_res": vert_leg_res,
        "vert_leg_vol": vert_leg_vol,
        "limb_res": limb_res,
        "limb_vol": limb_vol,
        "flat_res": flat_res,
        "open_res": open_res,
    }}))
    """
    data = run_blinder_script(blinder_bin, script)

    prof = data["prof_dict"]
    assert len(prof["stations"]) == 24
    assert prof["primary_axis"] == "Y"
    assert prof["views_used"] == ["side", "top"]
    assert prof["scale_m_per_px"] > 0

    # Ground-truth dimensions: width ~ 1.00m, length = 4.00m, height ~ 1.60m (within 5%).
    dx, dy, dz = prof["dimensions_m"]
    assert abs(dy - 4.0) / 4.0 < 0.05, prof["dimensions_m"]
    assert abs(dz - 1.6) / 1.6 < 0.05, prof["dimensions_m"]
    assert abs(dx - 1.0) / 1.0 < 0.05, prof["dimensions_m"]

    # Dict vs list form identical, alpha cutout matches white backdrop within 5%.
    assert prof["stations"] == data["prof_list"]["stations"]
    adx, ady, adz = data["prof_alpha"]["dimensions_m"]
    assert abs(ady - 4.0) / 4.0 < 0.05
    assert abs(adz - 1.6) / 1.6 < 0.05
    assert abs(adx - 1.0) / 1.0 < 0.05

    # Dorsal/ventral asymmetry & lateral variation captured:
    # Torso around station 12-13 should be deeper and wider than tail around station 1-2.
    tail_st = prof["stations"][1]
    torso_st = prof["stations"][13]
    head_st = prof["stations"][21]
    assert torso_st["rz"] > tail_st["rz"] * 2.0, (tail_st, torso_st)
    assert torso_st["rx"] > tail_st["rx"] * 2.0, (tail_st, torso_st)
    assert head_st["center"][2] > torso_st["center"][2], (torso_st, head_st)
    assert all(st["dorsal_z"] > st["ventral_z"] for st in prof["stations"])

    # Side-only fallback derives rx = rz * default_aspect (>= min_aspect_ratio).
    side_only = data["prof_side_only"]
    assert side_only["views_used"] == ["side"]
    for st in side_only["stations"]:
        ratio = st["rx"] / st["rz"]
        assert 0.45 <= ratio <= 0.65, ratio

    # Front-calibrated fallback scales height=1.6m and width~1.0m.
    front_cal = data["prof_front_cal"]
    assert abs(front_cal["dimensions_m"][2] - 1.6) / 1.6 < 0.05
    assert abs(front_cal["dimensions_m"][0] - 1.0) / 1.0 < 0.15, front_cal["dimensions_m"]

    # Profile loft geometry checks.
    loft = data["loft_res"]
    assert loft["non_manifold_edges"] == 0, loft
    assert loft["watertight"] is True, loft
    assert data["body_vol"] > 0.0, data["body_vol"]
    assert loft["quads"] / float(loft["faces"]) > 0.80, loft
    assert "UVMap" in loft["uv_layers"], loft
    l_dims = loft["bounds"]["dimensions"]
    assert abs(l_dims[1] - 4.0) / 4.0 < 0.08, l_dims
    assert abs(l_dims[2] - 1.6) / 1.6 < 0.10, l_dims
    assert abs(l_dims[0] - 1.0) / 1.0 < 0.10, l_dims

    # Hand-authored curved limb loft with subdiv + mirror_x.
    limb = data["limb_res"]
    assert limb["non_manifold_edges"] == 0, limb
    assert limb["watertight"] is True, limb
    assert data["limb_vol"] > 0.0, data["limb_vol"]
    assert limb["quads"] / float(limb["faces"]) > 0.90, limb
    # Mirror X creates symmetric bounds across X=0.
    assert limb["bounds"]["min"][0] < -0.35 and limb["bounds"]["max"][0] > 0.35, limb["bounds"]

    assert data["flat_res"]["watertight"] is True and data["flat_res"]["non_manifold_edges"] == 0
    assert data["open_res"]["watertight"] is False

    # primary_axis="X", explicit threshold+invert, asymmetric dorsal/ventral, vertical leg.
    assert data["prof_axis_x"]["primary_axis"] == "X"
    assert abs(data["prof_axis_x"]["dimensions_m"][0] - 4.0) < 0.05
    assert abs(data["prof_explicit_thresh"]["dimensions_m"][1] - 4.0) < 0.05
    asym = data["asym_res"]
    assert asym["watertight"] is True and asym["non_manifold_edges"] == 0
    assert abs(asym["bounds"]["max"][2] - 1.45) < 0.03 and abs(asym["bounds"]["min"][2] - 0.85) < 0.03
    vleg = data["vert_leg_res"]
    assert vleg["watertight"] is True and vleg["non_manifold_edges"] == 0 and data["vert_leg_vol"] > 0.0
    print("[PASS] test_ortho_extraction_and_profile_loft")


def test_anatomical_merge(blinder_bin: str) -> None:
    script = f"""
    import json
    import bmesh
    import blinder

    blinder.clear_scene()
    mat_skin = blinder.create_pbr_material("Skin", base_color=(0.25, 0.35, 0.20))
    mat_belly = blinder.create_pbr_material("Belly", base_color=(0.75, 0.70, 0.55))

    # Build intersecting torso + neck + 2 limbs with distinct materials.
    torso = blinder.create_uv_sphere("Torso", radius=0.55, location=(0.0, 0.0, 1.0), scale=(0.8, 1.35, 0.9))
    blinder.assign_material(torso, mat_skin)

    belly = blinder.create_uv_sphere("BellyPad", radius=0.42, location=(0.0, 0.05, 0.72), scale=(0.72, 1.15, 0.55))
    blinder.assign_material(belly, mat_belly)

    neck = blinder.create_cylinder("Neck", radius=0.22, depth=0.75, location=(0.0, 0.72, 1.32), rotation=(-0.55, 0.0, 0.0))
    blinder.assign_material(neck, mat_skin)

    leg_l = blinder.create_cylinder("LegL", radius=0.18, depth=0.95, location=(-0.30, -0.15, 0.48))
    leg_r = blinder.create_cylinder("LegR", radius=0.18, depth=0.95, location=(0.30, -0.15, 0.48))
    blinder.assign_material([leg_l, leg_r], mat_skin)

    # First merge with keep_originals=True so we can also test QuadriFlow path on the same parts.
    merged_voxel = blinder.merge_anatomical_parts(
        ["Torso", "BellyPad", "Neck", "LegL", "LegR"],
        "CreatureMerged",
        target_resolution=48,
        smooth_iterations=3,
        smooth_factor=0.5,
        preserve_materials=True,
        keep_originals=True,
        auto_uv=True,
    )

    merged_obj = blinder.get_object("CreatureMerged")
    mat_counts = {{}}
    for poly in merged_obj.data.polygons:
        m = merged_obj.data.materials[poly.material_index]
        mat_counts[m.name] = mat_counts.get(m.name, 0) + 1

    bm = bmesh.new()
    try:
        bm.from_mesh(merged_obj.data)
        merged_vol = float(bm.calc_volume(signed=True))
    finally:
        bm.free()

    merged_uvs = [layer.name for layer in merged_obj.data.uv_layers]

    # Second merge with quadriflow_faces=400 and keep_originals=False.
    merged_qf = blinder.merge_anatomical_parts(
        ["Torso", "BellyPad", "Neck", "LegL", "LegR"],
        "CreatureQuadriFlow",
        target_resolution=42,
        smooth_iterations=2,
        quadriflow_faces=400,
        preserve_materials=True,
        keep_originals=False,
    )
    remaining_names = sorted(o.name for o in blinder.list_objects())

    qf_obj = blinder.get_object("CreatureQuadriFlow")
    qf_mat_counts = {{}}
    for poly in qf_obj.data.polygons:
        m = qf_obj.data.materials[poly.material_index]
        qf_mat_counts[m.name] = qf_mat_counts.get(m.name, 0) + 1

    print({MARKER!r} + json.dumps({{
        "merged_voxel": merged_voxel,
        "mat_counts": mat_counts,
        "merged_vol": merged_vol,
        "merged_uvs": merged_uvs,
        "merged_qf": merged_qf,
        "qf_mat_counts": qf_mat_counts,
        "remaining_names": remaining_names,
    }}))
    """
    data = run_blinder_script(blinder_bin, script)

    mv = data["merged_voxel"]
    assert mv["non_manifold_edges"] == 0, mv
    assert mv["watertight"] is True, mv
    assert mv["connected_components"] == 1, mv
    assert data["merged_vol"] > 0.0, data["merged_vol"]
    assert set(mv["material_slots"]) == {"Skin", "Belly"}, mv
    assert data["mat_counts"].get("Skin", 0) > 0 and data["mat_counts"].get("Belly", 0) > 0, data["mat_counts"]
    assert len(data["merged_uvs"]) >= 1
    assert len(mv["parts_merged"]) == 5

    qf = data["merged_qf"]
    assert qf["non_manifold_edges"] == 0, qf
    assert qf["watertight"] is True, qf
    assert qf["connected_components"] == 1, qf
    assert qf["quads"] / float(qf["faces"]) > 0.85, qf
    assert 150 <= qf["faces"] <= 900, qf
    assert set(qf["material_slots"]) == {"Skin", "Belly"}, qf
    assert data["qf_mat_counts"].get("Skin", 0) > 0 and data["qf_mat_counts"].get("Belly", 0) > 0, data["qf_mat_counts"]
    assert data["remaining_names"] == ["CreatureMerged", "CreatureQuadriFlow"], data["remaining_names"]
    print("[PASS] test_anatomical_merge")


def test_socketed_spatial_qa(blinder_bin: str) -> None:
    script = f"""
    import json
    import blinder

    blinder.clear_scene()
    # 1. Legacy behavior check (no socket_pairs, no blinder_socket_parent).
    a = blinder.create_cube("LegacyA", size=1.0, location=(0.0, 0.0, 0.5))
    b = blinder.create_cube("LegacyB", size=1.0, location=(0.6, 0.0, 0.5))
    legacy_res = blinder.check_intersections(targets=[a, b])

    # 2. Anatomical socket scene:
    # - Skull at (0, 0, 1), size=1.0 -> [ -0.5..0.5, -0.5..0.5, 0.5..1.5 ]
    # - Tooth intersecting Skull (declared via socket_pairs)
    # - Eye intersecting Skull (declared via blinder_socket_parent custom property)
    # - FloatingTooth separated by 0.5m from Skull's +X face (declared via socket_pairs -> detached!)
    # - Torso + Arm accidentally penetrating each other
    blinder.clear_scene()
    skull = blinder.create_cube("Skull", size=1.0, location=(0.0, 0.0, 1.0))
    tooth = blinder.create_cube("Tooth", size=0.2, location=(0.45, 0.0, 0.6))
    eye = blinder.create_uv_sphere("Eye", radius=0.12, location=(-0.45, 0.25, 1.15))
    eye["blinder_socket_parent"] = "Skull"
    # Skull max X = 0.5; FloatingTooth center X = 1.1, size = 0.2 -> min X = 1.0 -> exact gap = 0.5m!
    floating_tooth = blinder.create_cube("FloatingTooth", size=0.2, location=(1.1, 0.0, 1.0))
    torso = blinder.create_cube("Torso", size=1.0, location=(0.0, -3.0, 1.0))
    arm = blinder.create_cube("Arm", size=0.6, location=(0.55, -3.0, 1.0))  # overlaps Torso by 0.25m

    res_with_arm_clip = blinder.check_intersections(
        socket_pairs=[["Skull", "Tooth"], ["Skull", "FloatingTooth"]],
    )

    # Separate Arm from Torso cleanly -> has_intersections should become False!
    blinder.set_transform(arm, location=(2.0, -3.0, 1.0))
    res_clean = blinder.check_intersections(
        socket_pairs=[["Skull", "Tooth"], ["Skull", "FloatingTooth"]],
    )

    # Respect respect_socket_metadata=False -> Eye/Skull becomes a regular intersection!
    res_no_meta = blinder.check_intersections(
        socket_pairs=[["Skull", "Tooth"], ["Skull", "FloatingTooth"]],
        respect_socket_metadata=False,
    )

    print({MARKER!r} + json.dumps({{
        "legacy_res": legacy_res,
        "res_with_arm_clip": res_with_arm_clip,
        "res_clean": res_clean,
        "res_no_meta": res_no_meta,
    }}))
    """
    data = run_blinder_script(blinder_bin, script)

    legacy = data["legacy_res"]
    assert set(legacy.keys()) == {
        "checked_objects",
        "has_intersections",
        "intersection_count",
        "touching_count",
        "intersections",
    }, legacy
    assert legacy["has_intersections"] is True and legacy["intersection_count"] == 1

    r1 = data["res_with_arm_clip"]
    assert r1["has_intersections"] is True, r1
    assert r1["intersection_count"] == 1, r1
    assert {r1["intersections"][0]["object_a"], r1["intersections"][0]["object_b"]} == {"Arm", "Torso"}, r1
    assert r1["socketed_count"] == 2, r1
    socketed_pairs = [{s["object_a"], s["object_b"]} for s in r1["socketed"]]
    assert {"Skull", "Tooth"} in socketed_pairs and {"Skull", "Eye"} in socketed_pairs, socketed_pairs
    assert all(s["classification"] == "socketed" for s in r1["socketed"])
    assert r1["detached_socket_count"] == 1, r1
    det = r1["detached_sockets"][0]
    assert {det["object_a"], det["object_b"]} == {"Skull", "FloatingTooth"}, det
    assert abs(det["min_distance"] - 0.5) < 1e-3, det

    r2 = data["res_clean"]
    assert r2["has_intersections"] is False, r2
    assert r2["intersection_count"] == 0, r2
    assert r2["socketed_count"] == 2, r2
    assert r2["detached_socket_count"] == 1, r2

    r3 = data["res_no_meta"]
    assert r3["has_intersections"] is True, r3
    assert r3["intersection_count"] == 1, r3
    assert {r3["intersections"][0]["object_a"], r3["intersections"][0]["object_b"]} == {"Skull", "Eye"}, r3
    assert r3["socketed_count"] == 1, r3
    print("[PASS] test_socketed_spatial_qa")


def test_mcp_organic_and_socketed_tools(blinder_bin: str, fixtures: dict[str, str]) -> None:
    client = MCPClient(blinder_bin)
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "organic-test", "version": "1.0"},
            },
        )
        assert "result" in init, init

        tools_resp = client.call("tools/list")
        tools_by_name = {t["name"]: t for t in tools_resp["result"]["tools"]}
        for tool_name in (
            "blinder_extract_ortho_profiles",
            "blinder_loft_organic",
            "blinder_merge_anatomical",
            "blinder_spatial_check",
        ):
            assert tool_name in tools_by_name, f"Missing tool {tool_name}"

        spatial_props = tools_by_name["blinder_spatial_check"]["inputSchema"]["properties"]
        assert "socket_pairs" in spatial_props
        assert "include_socketed" in spatial_props
        assert "respect_socket_metadata" in spatial_props

        # End-to-end organic workflow purely via MCP tools!
        client.call_tool("blinder_scene_reset", {})
        prof = client.call_tool(
            "blinder_extract_ortho_profiles",
            {
                "views": {"side": fixtures["side_white"], "top": fixtures["top_white"]},
                "target_length_m": 3.0,
                "num_stations": 16,
            },
        )
        assert len(prof["stations"]) == 16
        assert abs(prof["dimensions_m"][1] - 3.0) < 0.15

        body = client.call_tool(
            "blinder_loft_organic",
            {
                "name": "MCPBody",
                "stations": prof["stations"],
                "ring_segments": 16,
                "cap_ends": "rounded",
            },
        )
        assert body["watertight"] is True and body["non_manifold_edges"] == 0, body

        limb = client.call_tool(
            "blinder_loft_organic",
            {
                "name": "MCPLeg",
                "stations": [
                    {"center": [0.0, 0.0, 0.8], "rx": 0.18, "rz": 0.18},
                    {"center": [0.0, 0.0, 0.1], "rx": 0.12, "rz": 0.12},
                ],
                "ring_segments": 12,
                "cap_ends": "rounded",
            },
        )
        assert limb["watertight"] is True

        merged = client.call_tool(
            "blinder_merge_anatomical",
            {
                "parts": ["MCPBody", "MCPLeg"],
                "name": "MCPCreature",
                "target_resolution": 36,
                "smooth_iterations": 2,
                "preserve_materials": False,
                "keep_originals": False,
            },
        )
        assert merged["watertight"] is True and merged["non_manifold_edges"] == 0, merged
        assert merged["connected_components"] == 1, merged

        # Test socketed spatial QA via blinder_spatial_check!
        client.call_tool("blinder_scene_reset", {})
        client.call_tool(
            "blinder_compile_scene",
            {
                "spec": {
                    "version": "1.0",
                    "name": "SocketScene",
                    "objects": [
                        {"name": "Skull", "kind": "cube", "params": {"size": 1.0}, "location": [0.0, 0.0, 0.5]},
                        {"name": "Tooth", "kind": "cube", "params": {"size": 0.2}, "location": [0.45, 0.0, 0.5]},
                        {"name": "LooseTooth", "kind": "cube", "params": {"size": 0.2}, "location": [1.0, 0.0, 0.5]},
                    ],
                },
                "clear": True,
            },
        )
        check = client.call_tool(
            "blinder_spatial_check",
            {
                "check_intersections": True,
                "check_grounding": False,
                "socket_pairs": [["Skull", "Tooth"], ["Skull", "LooseTooth"]],
                "include_socketed": True,
            },
        )
        inter = check["intersections"]
        assert inter["has_intersections"] is False, inter
        assert inter["socketed_count"] == 1, inter
        assert inter["detached_socket_count"] == 1, inter
        assert abs(inter["detached_sockets"][0]["min_distance"] - 0.4) < 1e-3, inter
        print("[PASS] test_mcp_organic_and_socketed_tools")
    finally:
        client.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Workstream 5 organic modeling & socketed spatial QA tests.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()

    tmp_dir = Path(tempfile.mkdtemp(prefix="blinder_ortho_fixtures_"))
    try:
        fixtures = generate_ortho_fixtures(tmp_dir)
        test_ortho_extraction_and_profile_loft(args.blinder_bin, fixtures)
        test_anatomical_merge(args.blinder_bin)
        test_socketed_spatial_qa(args.blinder_bin)
        test_mcp_organic_and_socketed_tools(args.blinder_bin, fixtures)
        print("[PASS] organic_modeling_test")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
