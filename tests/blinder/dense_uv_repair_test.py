#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Dense-mesh UV margin capping and overlap repair.

A few hundred similar islands make Blender's default SCALED margin (0.02)
spend more of the unit square on gutters than on charts. Self-overlapping
projection islands also survive a rigid pack. This suite builds those cases
and checks that adaptive packing and uv_repair_overlaps clear them.

Usage:
    python3 tests/blinder/dense_uv_repair_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
import tempfile
import textwrap
import threading
from typing import Any


RPC_TIMEOUT_S = 60.0
CASE_TIMEOUT_S = 300.0


class StdioJsonRpcClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._stdout_q: queue.Queue[str | None] = queue.Queue()
        self._stderr: list[str] = []
        self._next_id = 0

        def _out() -> None:
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                self._stdout_q.put(line)
            self._stdout_q.put(None)

        def _err() -> None:
            assert self.proc.stderr is not None
            for line in self.proc.stderr:
                self._stderr.append(line)

        threading.Thread(target=_out, daemon=True).start()
        threading.Thread(target=_err, daemon=True).start()

    def call(self, method: str, params: dict[str, Any] | None = None, *, notify: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if not notify:
            self._next_id += 1
            payload["id"] = self._next_id
        if params is not None:
            payload["params"] = params
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        if notify:
            return {}
        line = self._stdout_q.get(timeout=RPC_TIMEOUT_S)
        if line is None:
            raise AssertionError(f"EOF during {method}\n{''.join(self._stderr)}")
        return json.loads(line)

    def close(self) -> None:
        if self.proc.poll() is None:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
            self.proc.wait(timeout=15)


def _check_schema(blinder_bin: str) -> None:
    client = StdioJsonRpcClient(blinder_bin)
    try:
        init = client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "dense-uv", "version": "1"}},
        )
        assert "result" in init, init
        client.call("notifications/initialized", notify=True)
        tools = client.call("tools/list")["result"]["tools"]
        schema = next(tool for tool in tools if tool["name"] == "blinder_uv")
        props = schema["inputSchema"]["properties"]
        assert schema["inputSchema"]["additionalProperties"] is False
        for key in ("adaptive_margin", "margin_budget", "max_unwrap_faces"):
            assert key in props, sorted(props)
        assert props["adaptive_margin"]["type"] == "boolean"
        assert props["adaptive_margin"]["default"] is True
        assert props["margin_budget"]["default"] == 0.25
        assert props["max_unwrap_faces"]["default"] == 4096
    finally:
        client.close()


_CASE = textwrap.dedent(
    r'''
    import json
    import math
    import time

    import bmesh
    import blinder

    from blinder import api
    from blinder.uv_islands import (
        _shelf_pack,
        capped_scaled_margin,
        capped_shelf_margin,
        overlapping_uv_faces,
        uv_quality,
    )


    def check(condition, message):
        if not condition:
            raise AssertionError(message)


    def triangle_count(mesh):
        return sum(max(len(poly.vertices) - 2, 0) for poly in mesh.polygons)


    def measure(obj):
        mesh = obj.data
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        layer = bm.loops.layers.uv.active
        started = time.perf_counter()
        names = [mat.name if mat is not None else None for mat in mesh.materials]
        quality = uv_quality(bm, layer, texture_size=1024.0, offending_limit=8, material_names=names)
        elapsed = time.perf_counter() - started
        bm.free()
        quality["_quality_s"] = elapsed
        quality["_faces"] = len(mesh.polygons)
        quality["_tris"] = triangle_count(mesh)
        return quality


    def dump(label, quality, extra=None):
        payload = {
            "label": label,
            "faces": quality["_faces"],
            "tris": quality["_tris"],
            "overlaps": quality["overlapping_uv_faces"],
            "unintentional": quality["unintentional_overlap_faces"],
            "cross": quality["cross_material_overlap_faces"],
            "coverage": quality["uv_coverage_pct"],
            "zero_area": quality["zero_area_uv_faces"],
            "out_of_unit": quality["out_of_unit_square"],
            "bounds": quality["bounds"],
            "quality_s": round(quality["_quality_s"], 3),
            "islands": {
                key: entry["island_count"] for key, entry in quality["by_material"].items()
            },
        }
        if extra:
            payload.update(extra)
        print("STAT " + json.dumps(payload), flush=True)
        return payload


    def link(name):
        mesh = blinder.data.meshes.new(name + "Mesh")
        obj = blinder.data.objects.new(name, mesh)
        blinder.context.scene.collection.objects.link(obj)
        return obj, mesh


    def add_materials(mesh, names):
        for name in names:
            mesh.materials.append(blinder.data.materials.new(name))


    def test_overlap_detector():
        tri = [(0, 0), (1, 0), (0, 1)]
        check(overlapping_uv_faces([tri, [(1, 0), (1, 1), (0, 1)]]) == 0, "adjacent triangles")
        check(overlapping_uv_faces([tri, tri[::-1], tri]) == 3, "coincident stack")
        check(overlapping_uv_faces([tri, [(0, 0), (100000, 0), (0, 100000)]]) == 2, "huge covering triangle")
        check(overlapping_uv_faces([tri, [(0, 0), (0, 0), (0, 0)]]) == 0, "degenerate triangle")


    def test_shelf_formula():
        check(capped_scaled_margin(0.02, 6, 0.25) == 0.02, "small island sets keep 0.02")
        capped = capped_scaled_margin(0.02, 1500, 0.25)
        check(capped < 0.005, capped)
        gap = capped_shelf_margin(0.01, 1500, 0.25)
        origins, scale, gap_used = _shelf_pack([(0.09, 0.09)] * 1500, gap)
        check(scale > 0.05, scale)
        check(abs(gap_used - gap) < 1e-9 or gap_used <= gap, gap_used)
        boxes = []
        side = 0.09 * scale
        for x, y in origins:
            boxes.append((x, y, x + side, y + side))
            check(x >= -1e-6 and y >= -1e-6 and x + side <= 1.0 + 1e-6 and y + side <= 1.0 + 1e-6, (x, y, side))
        boxes.sort()
        for index, box in enumerate(boxes):
            for other in boxes[index + 1 :]:
                if other[0] >= box[2] - 1e-8:
                    break
                overlaps = box[1] < other[3] - 1e-8 and other[1] < box[3] - 1e-8
                check(not overlaps, (box, other))
        area = len(boxes) * side * side
        check(area > 0.35, area)


    def make_quads(count):
        obj, mesh = link("DenseQuads")
        add_materials(mesh, ["AtlasA", "AtlasB"])
        bm = bmesh.new()
        grid = int(math.ceil(math.sqrt(count)))
        for index in range(count):
            ox = (index % grid) * 1.5
            oy = (index // grid) * 1.5
            face = bm.faces.new((
                bm.verts.new((ox, oy, 0.0)),
                bm.verts.new((ox + 1.0, oy, 0.0)),
                bm.verts.new((ox + 1.0, oy + 1.0, 0.0)),
                bm.verts.new((ox, oy + 1.0, 0.0)),
            ))
            face.material_index = index % 2
        bm.to_mesh(mesh)
        bm.free()
        mesh.update()
        return obj


    def clear_uvs(obj):
        while obj.data.uv_layers:
            obj.data.uv_layers.remove(obj.data.uv_layers[0])


    def test_quad_margin():
        obj = make_quads(1500)
        check(triangle_count(obj.data) == 3000, triangle_count(obj.data))
        started = time.perf_counter()
        api.uv_smart_project(obj, island_margin=0.02, angle_limit_deg=66.0, adaptive_margin=False)
        collapsed_s = time.perf_counter() - started
        collapsed = measure(obj)
        report = api.last_uv_margin_report()
        dump("quads-collapsed", collapsed, {"project_s": round(collapsed_s, 3), "margin_report": report})
        check(report["capped"] is False, report)
        check(abs(report["effective_margin"] - 0.02) < 1e-12, report)
        check(collapsed["overlapping_uv_faces"] == 0, collapsed["overlapping_uv_faces"])
        check(collapsed["uv_coverage_pct"] < 15.0, collapsed["uv_coverage_pct"])
        check(collapsed_s < 60.0, collapsed_s)

        clear_uvs(obj)
        started = time.perf_counter()
        api.uv_smart_project(obj, island_margin=0.02, angle_limit_deg=66.0, adaptive_margin=True)
        adaptive_s = time.perf_counter() - started
        adaptive = measure(obj)
        report = api.last_uv_margin_report()
        islands = sum(entry["island_count"] for entry in adaptive["by_material"].values())
        dump("quads-adaptive", adaptive, {"project_s": round(adaptive_s, 3), "margin_report": report, "island_total": islands})
        check(adaptive["_tris"] == 3000, adaptive["_tris"])
        check(islands >= 1200, islands)
        check(report["capped"] is True, report)
        check(report["effective_margin"] < 0.02, report)
        check(report["island_count"] >= 1200, report)
        check(adaptive["overlapping_uv_faces"] == 0, adaptive["overlapping_uv_faces"])
        check(adaptive["out_of_unit_square"] is False, adaptive["bounds"])
        check(adaptive["uv_coverage_pct"] >= 25.0, adaptive["uv_coverage_pct"])
        check(adaptive["uv_coverage_pct"] > collapsed["uv_coverage_pct"] * 4.0, (collapsed["uv_coverage_pct"], adaptive["uv_coverage_pct"]))
        check(adaptive["zero_area_uv_faces"] == 0, adaptive["zero_area_uv_faces"])
        check(adaptive["_quality_s"] < 15.0, adaptive["_quality_s"])
        check(adaptive_s < 60.0, adaptive_s)
        for name in ("AtlasA", "AtlasB"):
            entry = adaptive["by_material"][name]
            check(entry["overlapping_uv_faces"] == 0, entry)
            check(entry["face_count"] == 750, entry)


    def add_fold(bm, layer, origin, cells, material):
        verts = []
        for y in range(cells + 1):
            row = []
            for x in range(cells + 1):
                row.append(bm.verts.new((origin[0] + float(x), origin[1] + float(y), 0.0)))
            verts.append(row)
        half = cells // 2
        for y in range(cells):
            for x in range(cells):
                face = bm.faces.new((verts[y][x], verts[y][x + 1], verts[y + 1][x + 1], verts[y + 1][x]))
                face.material_index = material
                for loop in face.loops:
                    u = loop.vert.co.x - origin[0]
                    v = loop.vert.co.y - origin[1]
                    if u >= half:
                        u = (u - half) + 0.5
                    loop[layer].uv = (u / half, v / cells)


    def add_sentinel(bm, layer, material):
        origin = (80.0, 0.0, 0.0)
        coords = ((0.15, 0.2), (0.45, 0.2), (0.45, 0.55), (0.15, 0.55))
        face = bm.faces.new((
            bm.verts.new((origin[0], origin[1], 0.0)),
            bm.verts.new((origin[0] + 1.0, origin[1], 0.0)),
            bm.verts.new((origin[0] + 1.0, origin[1] + 1.0, 0.0)),
            bm.verts.new((origin[0], origin[1] + 1.0, 0.0)),
        ))
        face.material_index = material
        for loop, uv in zip(face.loops, coords):
            loop[layer].uv = uv
        return coords


    def read_material_uvs(obj, material):
        mesh = obj.data
        layer = mesh.uv_layers.active
        found = []
        for poly in mesh.polygons:
            if poly.material_index != material:
                continue
            found.append([
                (round(float(layer.data[loop_index].uv.x), 6), round(float(layer.data[loop_index].uv.y), 6))
                for loop_index in poly.loop_indices
            ])
        return found


    def test_fold_repair():
        obj, mesh = link("ShiftFold")
        add_materials(mesh, ["FoldA", "FoldB", "Sentinel"])
        bm = bmesh.new()
        layer = bm.loops.layers.uv.new("UVMap")
        add_fold(bm, layer, (0.0, 0.0, 0.0), 24, 0)
        add_fold(bm, layer, (40.0, 0.0, 0.0), 24, 1)
        sentinel = add_sentinel(bm, layer, 2)
        bm.to_mesh(mesh)
        bm.free()
        mesh.update()
        before_uv = read_material_uvs(obj, 2)
        check(before_uv == [list(sentinel)], before_uv)
        before = measure(obj)
        dump("fold-before", before)
        check(before["overlapping_uv_faces"] > 400, before["overlapping_uv_faces"])
        check(before["by_material"]["Sentinel"]["overlapping_uv_faces"] == 0, before["by_material"]["Sentinel"])
        started = time.perf_counter()
        report = api.uv_repair_overlaps(obj, margin=0.02, allow_exact_uv_stacks=True)
        elapsed = time.perf_counter() - started
        after = measure(obj)
        dump("fold-after", after, {
            "repair_s": round(elapsed, 3),
            "before_overlaps": report["before_overlaps"],
            "after_overlaps": report["after_overlaps"],
            "repair_passes": report["repair_passes"],
            "effective_margin": report["effective_margin"],
            "repaired_face_count": len(report["repaired_faces"]),
        })
        check(report["before_overlaps"] == before["overlapping_uv_faces"], report["before_overlaps"])
        check(report["after_overlaps"] == 0, report)
        check(after["overlapping_uv_faces"] == 0, after["overlapping_uv_faces"])
        check(after["unintentional_overlap_faces"] == 0, after["unintentional_overlap_faces"])
        check(after["out_of_unit_square"] is False, after["bounds"])
        check(after["by_material"]["FoldA"]["overlapping_uv_faces"] == 0, after["by_material"]["FoldA"])
        check(after["by_material"]["FoldB"]["overlapping_uv_faces"] == 0, after["by_material"]["FoldB"])
        check(after["by_material"]["Sentinel"]["overlapping_uv_faces"] == 0, after["by_material"]["Sentinel"])
        check(read_material_uvs(obj, 2) == before_uv, read_material_uvs(obj, 2))
        check(1 <= report["repair_passes"] <= 4, report["repair_passes"])
        check(elapsed < 60.0, elapsed)
        sentinel_index = next(poly.index for poly in mesh.polygons if poly.material_index == 2)
        check(sentinel_index not in report["repaired_faces"], sentinel_index)
        check("FoldA" in report["repaired_materials"] and "FoldB" in report["repaired_materials"], report["repaired_materials"])
        check("Sentinel" not in report["repaired_materials"], report["repaired_materials"])


    def make_noisy_sphere():
        blinder.ops.mesh.primitive_uv_sphere_add(segments=160, ring_count=80, radius=1.0)
        obj = blinder.context.active_object
        obj.name = "DenseSphere"
        import random
        rng = random.Random(3)
        for vert in obj.data.vertices:
            vert.co.x *= 1.0 + 0.35 * math.sin(vert.co.y * 9.0) + 0.15 * rng.uniform(-1, 1)
            vert.co.y *= 1.0 + 0.35 * math.sin(vert.co.z * 8.0)
            vert.co.z *= 1.0 + 0.35 * math.cos(vert.co.x * 7.0)
        obj.data.update()
        return obj


    def test_sphere_repair():
        obj = make_noisy_sphere()
        add_materials(obj.data, ["Skin", "SkinAlt", "Marker"])
        started = time.perf_counter()
        api.uv_smart_project(obj, island_margin=0.02, angle_limit_deg=40.0, adaptive_margin=True)
        project_s = time.perf_counter() - started
        projected = measure(obj)
        report = api.last_uv_margin_report()
        islands = sum(entry["island_count"] for entry in projected["by_material"].values())
        dump("sphere-projected", projected, {"project_s": round(project_s, 3), "margin_report": report, "island_total": islands})
        check(projected["_tris"] >= 20000, projected["_tris"])
        check(islands >= 1500, islands)
        check(report["capped"] is True, report)
        check(report["effective_margin"] < 0.02, report)
        check(projected["uv_coverage_pct"] >= 10.0, projected["uv_coverage_pct"])
        check(projected["out_of_unit_square"] is False, projected["bounds"])
        check(projected["zero_area_uv_faces"] < max(8, projected["_faces"] // 100), projected["zero_area_uv_faces"])
        check(project_s < 60.0, project_s)
        check(projected["_quality_s"] < 30.0, projected["_quality_s"])

        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bm.faces.ensure_lookup_table()
        layer = bm.loops.layers.uv.active
        for face in bm.faces:
            face.material_index = face.index % 2
        marker = ((0.05, 0.08), (0.22, 0.08), (0.22, 0.27))
        face = bm.faces.new((
            bm.verts.new((3.0, 0.0, 0.0)),
            bm.verts.new((3.4, 0.1, 0.0)),
            bm.verts.new((3.1, 0.5, 0.2)),
        ))
        face.material_index = 2
        for loop, uv in zip(face.loops, marker):
            loop[layer].uv = uv
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
        marker_before = read_material_uvs(obj, 2)

        started = time.perf_counter()
        repaired = api.uv_repair_overlaps(
            obj,
            margin=0.01,
            allow_exact_uv_stacks=True,
            max_unwrap_faces=0,
        )
        repair_s = time.perf_counter() - started
        after = measure(obj)
        dump("sphere-repaired", after, {
            "repair_s": round(repair_s, 3),
            "before_overlaps": repaired["before_overlaps"],
            "after_overlaps": repaired["after_overlaps"],
            "repair_passes": repaired["repair_passes"],
            "effective_margin": repaired["effective_margin"],
            "repaired_face_count": len(repaired["repaired_faces"]),
        })
        check(repaired["before_overlaps"] > 0, repaired["before_overlaps"])
        check(repaired["after_overlaps"] == 0, repaired)
        check(after["overlapping_uv_faces"] == 0, after["overlapping_uv_faces"])
        check(after["unintentional_overlap_faces"] == 0, after["unintentional_overlap_faces"])
        check(after["out_of_unit_square"] is False, after["bounds"])
        check(after["uv_coverage_pct"] >= 8.0, after["uv_coverage_pct"])
        check(after["by_material"]["Skin"]["overlapping_uv_faces"] == 0, after["by_material"]["Skin"])
        check(after["by_material"]["SkinAlt"]["overlapping_uv_faces"] == 0, after["by_material"]["SkinAlt"])
        check(after["cross_material_overlap_faces"] > 0, after["cross_material_overlap_faces"])
        check(read_material_uvs(obj, 2) == marker_before, read_material_uvs(obj, 2))
        check(1 <= repaired["repair_passes"] <= 4, repaired["repair_passes"])
        check(repair_s < 120.0, repair_s)
        check(after["_quality_s"] < 30.0, after["_quality_s"])
        check(after["_tris"] >= 20000, after["_tris"])


    def main():
        test_overlap_detector()
        test_shelf_formula()
        test_quad_margin()
        test_fold_repair()
        test_sphere_repair()
        print("DENSE_UV_OK", flush=True)


    main()
    '''
)


def test_dense_uv(blinder_bin: str) -> None:
    _check_schema(blinder_bin)
    with tempfile.TemporaryDirectory() as tmp:
        script = os.path.join(tmp, "dense_uv_case.py")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(_CASE)
        proc = subprocess.run(
            [blinder_bin, "--background", "--factory-startup", "--python-exit-code", "1", "--python", script],
            check=False,
            capture_output=True,
            text=True,
            timeout=CASE_TIMEOUT_S,
        )
    if proc.returncode != 0 or "DENSE_UV_OK" not in proc.stdout:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise AssertionError(f"dense UV case failed with code {proc.returncode}")
    for line in proc.stdout.splitlines():
        if line.startswith("STAT "):
            print(line)
    print("[PASS] dense UV margin capping, overlap detection, and repair")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: missing {args.blinder_bin}", file=sys.stderr)
        return 2
    test_dense_uv(args.blinder_bin)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
