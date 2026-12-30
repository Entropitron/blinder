#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""End-to-end tests for Blinder "Agent Eyes": blinder.spatial & diagnostic render modes.

Usage:
    python3 tests/blinder/agent_eyes_test.py /path/to/blinder
"""

from __future__ import annotations


import argparse
import base64
import json
import os
import queue
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from typing import Any


MARKER = "BLINDER_AGENT_EYES_JSON:"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
RPC_TIMEOUT_S = 180.0


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 180) -> tuple[subprocess.CompletedProcess[str], float]:
    start = time.monotonic()
    proc = subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)
    return proc, time.monotonic() - start


def extract_json_marker(stdout: str, marker: str = MARKER) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(marker):
            found = json.loads(line[len(marker):])
    if found is None:
        raise AssertionError(f"Expected marker {marker!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 240) -> tuple[dict[str, Any], float, str]:
    tmp = tempfile.mkdtemp(prefix="blinder_eyes_")
    try:
        script_path = os.path.join(tmp, "script.py")
        header = f"OUTDIR = {tmp!r}\n"
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(header + textwrap.dedent(source).lstrip("\n"))
        proc, elapsed = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}) in {elapsed:.3f}s:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout), elapsed, tmp
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def parse_png_dimensions(raw: bytes) -> tuple[int, int]:
    if len(raw) < 24 or raw[:8] != PNG_SIGNATURE or raw[12:16] != b"IHDR":
        raise AssertionError(f"Invalid PNG bytes (len={len(raw)}, head={raw[:16]!r})")
    return struct.unpack(">II", raw[16:24])


class StdioMcpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._q: queue.Queue[str | None] = queue.Queue()
        self._stderr: list[str] = []
        self._id = 0

        def _out() -> None:
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                self._q.put(line)
            self._q.put(None)

        def _err() -> None:
            assert self.proc.stderr is not None
            for line in self.proc.stderr:
                self._stderr.append(line)

        threading.Thread(target=_out, daemon=True).start()
        threading.Thread(target=_err, daemon=True).start()

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        req_id = self._id
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}) + "\n")
        self.proc.stdin.flush()
        line = self._q.get(timeout=RPC_TIMEOUT_S)
        if line is None:
            raise AssertionError(f"EOF waiting for {method!r}.\nSTDERR:\n{''.join(self._stderr)}")
        return json.loads(line)

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, resp
        return resp["result"]

    def close(self) -> int:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        return self.proc.wait(timeout=15.0)


def test_spatial_intersections_grounding_placement_and_raycast(blinder_bin: str) -> None:
    script = r"""
    import json, math, blinder

    # 1. Intersections: overlapping vs flush touching vs parent-child ignore.
    a = blinder.create_cube("BoxA", size=2.0, location=(0.0, 0.0, 1.0))
    b = blinder.create_cube("BoxB", size=2.0, location=(1.5, 0.0, 1.0))  # overlaps by 0.5m along X
    inter_overlap = blinder.check_intersections(targets=[a, b])

    blinder.set_parent(b, a, keep_transform=True)
    inter_ignore_pc = blinder.check_intersections(targets=[a, b], ignore_parent_child=True)
    blinder.clear_parent(b, keep_transform=True)

    # Separate BoxB cleanly -> 0 intersections.
    blinder.set_transform(b, location=(5.0, 0.0, 1.0))
    inter_sep = blinder.check_intersections(targets=[a, b])

    # Place BoxB flush on top of BoxA -> 0 intersections, 1 touching!
    place_res = blinder.place_on_top(b, a, align_xy="center")
    inter_flush = blinder.check_intersections(targets=[a, b], include_touching=True)

    # 2. Rotated cube exact tight vertex grounding (45 deg around Y -> half-height = sqrt(2)).
    blinder.clear_scene()
    tilted = blinder.create_cube("Tilted", size=2.0, location=(0.0, 0.0, 3.0), rotation=(0.0, math.pi / 4.0, 0.0))
    snap_res = blinder.snap_to_ground([tilted], ground_z=0.0)
    ground_tilted = blinder.check_grounding(targets=[tilted], ground_z=0.0)

    # 3. Grounding classification: grounded table, supported mug, floating lamp, sinking post.
    blinder.clear_scene()
    table = blinder.create_cube("Table", size=2.0, location=(0.0, 0.0, 1.0))  # z in [0, 2]
    mug = blinder.create_cube("Mug", size=0.4, location=(5.0, 5.0, 10.0))
    blinder.place_on_top(mug, table, align_xy="center")
    lamp = blinder.create_cube("Lamp", size=0.4, location=(0.0, 0.0, 4.0))  # floating above mug/table
    post = blinder.create_cube("Post", size=1.0, location=(4.0, 0.0, 0.2))  # min_z = -0.3 -> sinking
    ground_all = blinder.check_grounding(ground_z=0.0)

    # 4. Raycast hit (downward onto Mug top at z=2.4) and miss.
    hit_res = blinder.raycast((0.0, 0.0, 5.0), (0.0, 0.0, -1.0), targets=[table, mug])
    miss_res = blinder.raycast((20.0, 20.0, 5.0), (0.0, 0.0, -1.0))

    # 5. align_objects: MIN, CENTER, MAX, and DISTRIBUTE.
    blinder.clear_scene()
    p1 = blinder.create_cube("P1", size=1.0, location=(0.0, 0.0, 0.5))
    p2 = blinder.create_cube("P2", size=1.0, location=(1.0, 3.0, 0.5))
    p3 = blinder.create_cube("P3", size=1.0, location=(10.0, -2.0, 0.5))
    blinder.align_objects([p1, p2, p3], axis="X", mode="DISTRIBUTE")
    blinder.align_objects([p1, p2, p3], axis="Y", mode="CENTER")
    aligned_locs = {o.name: [round(v, 5) for v in o.location] for o in [p1, p2, p3]}

    # Joined distant cube makes the AABB overlap 0.1 m while the face penetration is 0.05 m.
    blinder.clear_scene()
    big = blinder.create_cube("Big", size=2.0, location=(0.0, 0.0, 1.0))
    far = blinder.create_cube("Far", size=0.2, location=(4.0, 0.0, 1.0))
    blinder.join([big, far], name="JoinedBig")
    small = blinder.create_cube("Small", size=0.1, location=(1.0, 0.0, 1.0))
    joined_face = blinder.check_intersections(targets=["JoinedBig", small])

    blinder.clear_scene()
    blinder.create_cube("Outer", size=2.0, location=(0.0, 0.0, 1.0))
    blinder.create_cube("Inner", size=0.2, location=(0.0, 0.0, 1.0))
    contained = blinder.check_intersections(targets=["Outer", "Inner"])

    blinder.clear_scene()
    opened_cube = blinder.create_cube("Open", size=2.0, location=(0.0, 0.0, 1.0))
    blinder.create_cube("Solid", size=2.0, location=(1.5, 0.0, 1.0))
    import bmesh
    mesh = opened_cube.data
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.faces.ensure_lookup_table()
    bm.faces.remove(bm.faces[0])
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    open_mesh = blinder.check_intersections(targets=["Open", "Solid"])

    # Probe sits in the pocket of a U. The convex hull contains it; the mesh does not.
    blinder.clear_scene()
    left = blinder.create_cube("Left", size=0.4, location=(-0.6, 0.0, 0.5))
    right = blinder.create_cube("Right", size=0.4, location=(0.6, 0.0, 0.5))
    back = blinder.create_cube("Back", size=0.4, location=(0.0, -0.6, 0.5))
    blinder.join([left, right, back], name="Concave")
    blinder.create_cube("Probe", size=0.2, location=(0.0, 0.15, 0.5))
    concave_pocket = blinder.check_intersections(targets=["Concave", "Probe"])

    print("BLINDER_AGENT_EYES_JSON:" + json.dumps({
        "inter_overlap": inter_overlap,
        "joined_face": joined_face,
        "contained": contained,
        "open_mesh": open_mesh,
        "concave_pocket": concave_pocket,
        "inter_ignore_pc": inter_ignore_pc,
        "inter_sep": inter_sep,
        "place_res": place_res,
        "inter_flush": inter_flush,
        "snap_res": snap_res,
        "ground_tilted": ground_tilted,
        "ground_all": ground_all,
        "hit_res": hit_res,
        "miss_res": miss_res,
        "aligned_locs": aligned_locs,
    }))
    """
    data, elapsed, tmp = launch_script(blinder_bin, script)
    try:
        assert data["inter_overlap"]["has_intersections"] is True
        assert data["inter_overlap"]["intersection_count"] == 1
        overlap = data["inter_overlap"]["intersections"][0]
        assert abs(overlap["min_overlap_depth"] - 0.5) < 1e-3
        assert abs(overlap["min_aabb_overlap"] - 0.5) < 1e-3
        assert abs(overlap["penetration_depth"] - 0.5) < 1e-3
        joined = data["joined_face"]["intersections"][0]
        assert abs(joined["min_overlap_depth"] - 0.1) < 1e-3, joined
        assert abs(joined["min_aabb_overlap"] - 0.1) < 1e-3, joined
        assert abs(joined["penetration_depth"] - 0.05) < 1e-3, joined
        contained = data["contained"]["intersections"][0]
        assert contained["classification"] == "contained", contained
        assert contained["contained_object"] == "Inner", contained
        assert contained["penetration_depth"] is not None and contained["penetration_depth"] > 0.5, contained
        opened = data["open_mesh"]["intersections"][0]
        assert opened["penetration_depth"] is None, opened
        assert opened["penetration_depth_reason"], opened
        assert data["concave_pocket"]["has_intersections"] is False, data["concave_pocket"]

        assert data["inter_ignore_pc"]["has_intersections"] is False
        assert data["inter_sep"]["has_intersections"] is False

        assert abs(data["place_res"]["support_surface_z"] - 2.0) < 1e-4
        assert data["place_res"]["used_raycast"] is True
        assert data["inter_flush"]["has_intersections"] is False
        assert data["inter_flush"]["touching_count"] == 1

        # Tilted cube snapped tightly to z=0.0.
        assert abs(data["snap_res"][0]["new_min_z"]) < 1e-5
        assert data["ground_tilted"]["objects"][0]["status"] == "grounded"
        assert abs(data["ground_tilted"]["objects"][0]["min_z"]) < 1e-4

        status_by_name = {o["object"]: o for o in data["ground_all"]["objects"]}
        assert status_by_name["Table"]["status"] == "grounded"
        assert status_by_name["Mug"]["status"] == "supported" and status_by_name["Mug"]["supported_by"] == "Table"
        assert status_by_name["Lamp"]["status"] == "floating" and status_by_name["Lamp"]["nearest_support"]["object"] == "Mug"
        assert status_by_name["Post"]["status"] == "sinking"

        assert data["hit_res"]["hit"] is True and data["hit_res"]["object"] == "Mug"
        assert abs(data["hit_res"]["location"][2] - 2.4) < 1e-4
        assert data["hit_res"]["normal"][2] > 0.99
        assert data["miss_res"]["hit"] is False

        assert abs(data["aligned_locs"]["P2"][0] - 5.0) < 1e-4
        assert abs(data["aligned_locs"]["P2"][1] - 0.0) < 1e-4 and abs(data["aligned_locs"]["P3"][1] - 0.0) < 1e-4

        print(
            f"[PASS] test_spatial_intersections_grounding_placement_and_raycast ({elapsed:.3f}s): "
            f"BVH overlap/touching, tight 45deg snap, grounded/supported/floating/sinking, raycast, align"
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_diagnostic_render_modes_pixels_and_restoration(blinder_bin: str) -> None:
    script = r"""
    import json, os, blinder, numpy as np, blinder

    def load_rgb(path):
        img = blinder.data.images.load(path, check_existing=False)
        try:
            w, h = img.size[0], img.size[1]
            buf = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(buf)
            return buf.reshape((h, w, 4))[:, :, :3].copy()
        finally:
            blinder.data.images.remove(img)

    # Snapshot initial scene color-management & material state.
    scene = blinder.context.scene
    init_vt = scene.view_settings.view_transform
    init_override = blinder.context.view_layer.material_override

    # 1. Face orientation: outward cube (blue) vs inverted cube (red).
    out_cube = blinder.create_cube("OutCube", size=2.0, calc_uvs=True)
    p_face_out = os.path.join(OUTDIR, "face_out.png")
    blinder.render_view(p_face_out, targets=[out_cube], view="front", resolution=(64, 64), samples=2, mode="face_orientation", background_color=(0.0, 0.0, 0.0, 1.0))
    arr_out = load_rgb(p_face_out)
    center_out = arr_out[20:44, 20:44]

    blinder.recalc_normals(out_cube, inside=True)
    p_face_inv = os.path.join(OUTDIR, "face_inv.png")
    blinder.render_view(p_face_inv, targets=[out_cube], view="front", resolution=(64, 64), samples=2, mode="face_orientation", background_color=(0.0, 0.0, 0.0, 1.0))
    arr_inv = load_rgb(p_face_inv)
    center_inv = arr_inv[20:44, 20:44]
    blinder.recalc_normals(out_cube, inside=False)

    # 2. UV checker: UV cube has high spatial pattern variance vs no-UV cube spatially flat.
    p_uv_yes = os.path.join(OUTDIR, "uv_yes.png")
    blinder.render_view(p_uv_yes, targets=[out_cube], view="front", resolution=(64, 64), samples=2, mode="uv_checker")
    std_uv_yes = float(load_rgb(p_uv_yes)[16:48, 16:48].mean(axis=-1).std())

    no_uv_cube = blinder.create_cube("NoUvCube", size=2.0, location=(10.0, 0.0, 0.0), calc_uvs=False)
    p_uv_no = os.path.join(OUTDIR, "uv_no.png")
    blinder.render_view(p_uv_no, targets=[no_uv_cube], view="front", resolution=(64, 64), samples=2, mode="uv_checker")
    std_uv_no = float(load_rgb(p_uv_no)[16:48, 16:48].mean(axis=-1).std())

    # 3. Clay & Wireframe modes render non-empty images.
    p_clay = os.path.join(OUTDIR, "clay.png")
    blinder.render_view(p_clay, targets=[out_cube], view="iso", resolution=(64, 64), samples=4, mode="clay")
    std_clay = float(load_rgb(p_clay).std())

    p_wf = os.path.join(OUTDIR, "wireframe.png")
    blinder.render_view(p_wf, targets=[out_cube], view="iso", resolution=(64, 64), samples=4, mode="wireframe")
    std_wf = float(load_rgb(p_wf).std())

    # 4. Object-ID segmentation on TWO LINKED DUPLICATES sharing the same blinder.types.Mesh!
    blinder.clear_scene()
    c1 = blinder.create_cube("PartLeft", size=2.0, location=(-1.6, 0.0, 0.0))
    c2 = blinder.duplicate(c1, name="PartRight", linked=True, location=(1.6, 0.0, 0.0))
    orig_c1_color = tuple(float(v) for v in c1.color)
    orig_c2_color = tuple(float(v) for v in c2.color)

    p_id = os.path.join(OUTDIR, "object_id.png")
    id_res = blinder.render_view(p_id, targets=[c1, c2], view="front", resolution=(128, 64), samples=2, mode="object_id")
    arr_id = load_rgb(p_id)
    legend = id_res["object_id_legend"]

    matched_counts = {}
    for entry in legend:
        rgb = np.array(entry["color_rgb"], dtype=np.float32)
        dist = np.abs(arr_id - rgb[None, None, :]).max(axis=-1)
        matched_counts[entry["object"]] = int((dist < 0.03).sum())

    bg_black_count = int((arr_id.max(axis=-1) < 0.01).sum())

    # Confirm zero leaks and complete state restoration!
    leaked_mats = [m.name for m in blinder.data.materials if m.name.startswith("__blinder_")]
    leaked_worlds = [w.name for w in blinder.data.worlds if w.name.startswith("__blinder_")]

    print("BLINDER_AGENT_EYES_JSON:" + json.dumps({
        "out_mean_rgb": [round(float(center_out[:, :, i].mean()), 3) for i in range(3)],
        "inv_mean_rgb": [round(float(center_inv[:, :, i].mean()), 3) for i in range(3)],
        "std_uv_yes": round(std_uv_yes, 4),
        "std_uv_no": round(std_uv_no, 4),
        "std_clay": round(std_clay, 4),
        "std_wf": round(std_wf, 4),
        "shared_mesh": c1.data == c2.data,
        "legend": legend,
        "matched_counts": matched_counts,
        "bg_black_count": bg_black_count,
        "vt_restored": scene.view_settings.view_transform == init_vt,
        "override_restored": blinder.context.view_layer.material_override == init_override,
        "colors_restored": (tuple(float(v) for v in c1.color) == orig_c1_color and tuple(float(v) for v in c2.color) == orig_c2_color),
        "leaked_mats": leaked_mats,
        "leaked_worlds": leaked_worlds,
    }))
    """
    data, elapsed, tmp = launch_script(blinder_bin, script)
    try:
        # Face orientation: outward = blue dominant, inverted = red dominant!
        or_, og, ob = data["out_mean_rgb"]
        ir, ig, ib = data["inv_mean_rgb"]
        assert ob > 0.65 and or_ < 0.25, f"Outward face should be blue: {data['out_mean_rgb']}"
        assert ir > 0.65 and ib < 0.25, f"Inverted face should be red: {data['inv_mean_rgb']}"

        # UV checker: patterned cube has strong contrast, no-UV cube is flat!
        assert data["std_uv_yes"] > 0.25, data["std_uv_yes"]
        assert data["std_uv_no"] < 0.02, data["std_uv_no"]

        # Clay and wireframe non-flat.
        assert data["std_clay"] > 0.05 and data["std_wf"] > 0.05, data

        # Object-ID on linked duplicates sharing the same Mesh: both match exact legend RGB!
        assert data["shared_mesh"] is True
        assert len(data["legend"]) == 2
        assert data["matched_counts"]["PartLeft"] > 400, data["matched_counts"]
        assert data["matched_counts"]["PartRight"] > 400, data["matched_counts"]
        assert data["bg_black_count"] > 1000, data["bg_black_count"]

        assert data["vt_restored"] and data["override_restored"] and data["colors_restored"], data
        assert data["leaked_mats"] == [] and data["leaked_worlds"] == [], data

        print(
            f"[PASS] test_diagnostic_render_modes_pixels_and_restoration ({elapsed:.3f}s): "
            f"face_orientation (B={ob}/R={ir}), uv_checker (std {data['std_uv_yes']} vs {data['std_uv_no']}), "
            f"clay, wireframe, linked object_id ({data['matched_counts']}), zero leaks"
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_mcp_agent_eyes_workflow(blinder_bin: str) -> None:
    client = StdioMcpClient(blinder_bin)
    start = time.monotonic()
    try:
        client.call("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "eyes-test", "version": "1"}})
        client.notify("notifications/initialized")

        # 1. Create a floating pedestal and a floating cube.
        client.call_tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Eyes",
                    "units": "meters",
                    "objects": [
                        {"name": "Pedestal", "kind": "cube", "params": {"size": 2.0}, "location": [0.0, 0.0, 2.5]},
                        {"name": "TopBox", "kind": "cube", "params": {"size": 0.8}, "location": [2.0, 1.0, 6.0]},
                    ],
                },
            },
        )

        # 2. Spatial check detects both floating.
        chk1 = json.loads(client.call_tool("blinder_spatial_check")["content"][0]["text"])
        assert chk1["grounding"]["all_grounded_or_supported"] is False
        assert chk1["grounding"]["summary"]["floating"] == 2

        # 3. Snap Pedestal to ground and place TopBox cleanly on top.
        snap = client.call_tool("blinder_spatial_place", {"action": "snap_to_ground", "targets": ["Pedestal"], "ground_z": 0.0})
        assert snap["isError"] is False
        place = client.call_tool(
            "blinder_spatial_place",
            {"action": "place_on_top", "target": "TopBox", "support": "Pedestal", "align_xy": "center"},
        )
        assert place["isError"] is False

        # 4. Re-check: all grounded/supported, zero intersections!
        chk2 = json.loads(client.call_tool("blinder_spatial_check")["content"][0]["text"])
        assert chk2["grounding"]["all_grounded_or_supported"] is True, chk2
        assert chk2["intersections"]["has_intersections"] is False, chk2

        # 5. Raycast hits TopBox!
        rc_res = json.loads(
            client.call_tool("blinder_spatial_raycast", {"origin": [0.0, 0.0, 10.0], "direction": [0.0, 0.0, -1.0]})["content"][0]["text"]
        )
        assert rc_res["hit"] is True and rc_res["object"] == "TopBox", rc_res

        # 6. Vision-native object_id render over MCP returns legend + inline PNG!
        oid = client.call_tool(
            "blinder_render_view",
            {"mode": "object_id", "view": "iso", "resolution": [96, 64], "samples": 2},
        )
        assert oid["isError"] is False and len(oid["content"]) == 2
        oid_meta = json.loads(oid["content"][0]["text"])
        assert oid_meta["mode"] == "object_id" and len(oid_meta["object_id_legend"]) == 2
        assert parse_png_dimensions(base64.b64decode(oid["content"][1]["data"])) == (96, 64)

        # 7. Vision-native multiview face_orientation contact sheet over MCP!
        mv = client.call_tool(
            "blinder_render_multiview",
            {"mode": "face_orientation", "views": ["front", "iso"], "resolution": [64, 64], "samples": 2},
        )
        assert mv["isError"] is False and len(mv["content"]) == 2
        mv_meta = json.loads(mv["content"][0]["text"])
        assert mv_meta["mode"] == "face_orientation"
        w, h = parse_png_dimensions(base64.b64decode(mv["content"][1]["data"]))
        assert w >= 128 and h >= 64

        assert client.close() == 0
        elapsed = time.monotonic() - start
        print(
            f"[PASS] test_mcp_agent_eyes_workflow ({elapsed:.3f}s): "
            f"spatial check/place/raycast + inline object_id (96x64) + face_orientation sheet ({w}x{h})"
        )
    finally:
        if client.proc.poll() is None:
            client.proc.kill()
            client.proc.wait(timeout=10.0)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder Agent Eyes spatial & diagnostic render tests.")
    parser.add_argument("blinder_bin", help="Path to installed Blinder executable")
    args = parser.parse_args()

    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: Blinder binary not found: {args.blinder_bin}", file=sys.stderr)
        return 2

    for fn in (
        test_spatial_intersections_grounding_placement_and_raycast,
        test_diagnostic_render_modes_pixels_and_restoration,
        test_mcp_agent_eyes_workflow,
    ):
        fn(args.blinder_bin)

    print("All Blinder Agent Eyes tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
