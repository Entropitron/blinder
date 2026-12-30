#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Parametric generators, BVH scatter, Scene IR, and MCP coverage.

Usage:
    python3 tests/blinder/generators_test.py /path/to/blinder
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


MARKER = "BLINDER_GENERATORS_JSON:"


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 300) -> tuple[subprocess.CompletedProcess[str], float]:
    start = time.monotonic()
    proc = subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)
    return proc, time.monotonic() - start


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER):])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 300) -> tuple[dict[str, Any], float]:
    tmp = tempfile.mkdtemp(prefix="blinder_gen_")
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
        return extract_json_marker(proc.stdout), elapsed
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "120"],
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
        return json.loads(line)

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
        assert res["isError"] is False, f"Tool {name} failed: {res['content'][0]['text']}"
        return json.loads(res["content"][0]["text"])

    def close(self) -> int:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        self.proc.wait(timeout=20)
        return int(self.proc.returncode or 0)

    def force_close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=10)


def test_parametric_generators_and_scatter(blinder_bin: str) -> None:
    script = r"""
    import json
    import blinder

    def audit(label):
        inter = blinder.check_intersections()
        ground = blinder.check_grounding(ground_z=0.0)
        qa = blinder.validate_asset(preset="game_realtime")
        scales = []
        for obj in blinder.list_objects():
            if obj.type != "MESH":
                continue
            scales.append([round(float(v), 6) for v in obj.scale])
            mesh = obj.data
            assert mesh.uv_layers.active is not None, label
        report = {
            "intersections": inter["has_intersections"],
            "intersection_count": inter["intersection_count"],
            "pairs": inter["intersections"][:4],
            "grounded": ground["all_grounded_or_supported"],
            "ground_summary": ground["summary"],
            "floaters": [item for item in ground["objects"] if item["status"] not in ("grounded", "supported")][:6],
            "qa_passed": qa["passed"],
            "qa_errors": [f for f in qa["findings"] if f["severity"] == "error"][:8],
            "scales": scales,
        }
        if inter["has_intersections"] or not ground["all_grounded_or_supported"] or not qa["passed"]:
            raise AssertionError(label + " " + json.dumps(report))
        if any(scale != [1.0, 1.0, 1.0] for scale in scales):
            raise AssertionError(label + " scale " + json.dumps(scales))
        return report

    catalog = blinder.list_generators()
    assert catalog["count"] == 17
    assert set(blinder.GENERATOR_CATALOG) == {
        "room_shell", "table", "chair", "cabinet", "staircase", "beveled_enclosure",
        "tree", "cable", "rock", "fence", "terrain", "impostor",
        "profile_extrude", "lathe", "sweep", "loft", "grille",
    }

    blinder.clear_scene()
    room = blinder.create_room_shell()
    audit("room_shell")
    assert "floor" in room["parts"] and "wall_back" in room["parts"] and "wall_left" in room["parts"]

    blinder.clear_scene()
    blinder.create_room_shell(name="Closed", open_front=False, open_right=False, doorway=True, window=True)
    audit("room_shell_openings")

    blinder.clear_scene()
    table = blinder.generate_asset("table", name="DiningTable")
    audit("table")
    assert table["parts"]["top"].name.startswith("DiningTable_Top")

    blinder.clear_scene()
    blinder.create_table(name="Square", leg_style="square", width=1.2, depth=0.7)
    audit("table_square")

    blinder.clear_scene()
    blinder.create_chair()
    audit("chair")
    blinder.clear_scene()
    blinder.create_chair(name="Armchair", armrests=True)
    audit("chair_arms")

    blinder.clear_scene()
    blinder.create_cabinet()
    audit("cabinet")

    blinder.clear_scene()
    blinder.create_staircase(steps=8, total_height=2.4, total_run=2.8)
    audit("staircase")
    blinder.clear_scene()
    blinder.create_staircase(name="RailStair", steps=6, total_height=1.8, total_run=2.1, handrail=True)
    audit("staircase_rail")

    blinder.clear_scene()
    blinder.create_beveled_enclosure()
    audit("enclosure")

    blinder.clear_scene()
    table = blinder.create_table(name="ScatterTable")
    proto = blinder.create_cube("Proto", size=0.08, location=(4.0, 0.0, 0.04))
    mat = blinder.create_pbr_material("ProtoMat", base_color=(0.2, 0.35, 0.7, 1.0), roughness=0.4)
    blinder.assign_material(proto, mat)
    first = blinder.scatter_on_surface(
        table["parts"]["top"],
        [proto],
        count=8,
        seed=42,
        min_spacing=0.12,
        margin=0.03,
        scale_range=(0.9, 1.1),
        prefix="Doll",
    )
    audit("scatter")
    assert first["placed_count"] > 0, first
    assert first["seed"] == 42
    first_locs = sorted(
        [round(float(v), 6) for v in obj.location] for obj in first["objects"]
    )

    blinder.clear_scene()
    table = blinder.create_table(name="ScatterTable")
    proto = blinder.create_cube("Proto", size=0.08, location=(4.0, 0.0, 0.04))
    mat = blinder.create_pbr_material("ProtoMat", base_color=(0.2, 0.35, 0.7, 1.0), roughness=0.4)
    blinder.assign_material(proto, mat)
    second = blinder.scatter_on_surface(
        table["parts"]["top"],
        [proto],
        count=8,
        seed=42,
        min_spacing=0.12,
        margin=0.03,
        scale_range=(0.9, 1.1),
        prefix="Doll",
    )
    second_locs = sorted(
        [round(float(v), 6) for v in obj.location] for obj in second["objects"]
    )
    assert first["placed_count"] == second["placed_count"]
    assert first_locs == second_locs, (first_locs, second_locs)
    audit("scatter_repeat")

    blinder.clear_scene()
    tree = blinder.generate_asset("tree", name="Oak", height=1.2, radius=0.08, canopy_radius=0.35)
    tree_audit = audit("tree")
    trunk = tree["parts"]["trunk"]
    assert len(trunk.data.polygons) > 8
    canopy_z = min(float(v.co.z) for v in tree["parts"]["canopy"].data.vertices)
    trunk_top = max(float(v.co.z) for v in trunk.data.vertices)
    assert canopy_z > trunk_top

    blinder.clear_scene()
    cable = blinder.generate_asset("cable", name="Lead", start=(0.0, 0.0, 0.0), end=(0.8, 0.2, 0.4), radius=0.02)
    audit("cable")
    assert len(cable["parts"]["cable"].data.polygons) > 8

    blinder.clear_scene()
    rock = blinder.generate_asset("rock", name="Stone", radius=0.3, amount=0.08, seed=3, subdivisions=1)
    audit("rock")
    rock_zs = [float(v.co.z) for v in rock["parts"]["body"].data.vertices]
    assert min(rock_zs) <= 1e-4 and max(rock_zs) > 0.2

    blinder.clear_scene()
    fence = blinder.generate_asset("fence", name="Yard", length=1.6, height=0.8, posts=3)
    audit("fence")
    assert len(fence["parts"]["fence"].data.polygons) > 20

    blinder.clear_scene()
    terrain = blinder.generate_asset("terrain", name="Hill", size=2.0, vertices=5, strength=0.4, seed=3.0)
    audit("terrain")
    ground = terrain["parts"]["ground"]
    zs = [float(v.co.z) for v in ground.data.vertices]
    assert len(ground.data.polygons) > 4
    assert max(zs) - min(zs) > 0.02, (min(zs), max(zs))

    blinder.clear_scene()
    import os
    import tempfile
    import numpy as np
    from blinder.textures import _write_png
    height_path = os.path.join(tempfile.mkdtemp(prefix="blinder_height_"), "h.png")
    ramp = np.zeros((4, 4), dtype=np.float64)
    ramp[:, 2:] = 1.0
    _write_png(height_path, ramp, depth=8)
    mapped = blinder.generate_asset(
        "terrain", name="Mapped", size=1.0, vertices=4, strength=0.0, seed=1.0, heightmap=height_path, height=0.4,
    )
    audit("terrain_heightmap")
    mapped_z = [float(v.co.z) for v in mapped["parts"]["ground"].data.vertices]
    assert max(mapped_z) - min(mapped_z) > 0.15, (min(mapped_z), max(mapped_z))

    blinder.clear_scene()
    blinder.generate_asset("rock", name="Photo", radius=0.25, amount=0.05, seed=1, subdivisions=1)
    card = blinder.generate_asset("impostor", name="Card", source="Photo_Body", resolution=16, samples=1)
    audit("impostor")
    assert len(card["parts"]["card"].data.polygons) == 6
    assert any(node.type == "TEX_IMAGE" for node in card["parts"]["card"].data.materials[0].node_tree.nodes)

    blinder.clear_scene()
    extruded = blinder.generate_asset("profile_extrude", name="Bar", depth=0.3, segments=2)
    audit("profile_extrude")
    bar = extruded["parts"]["profile"].data
    assert len(bar.polygons) == 10
    assert all(len(poly.vertices) == 4 for poly in bar.polygons)

    blinder.clear_scene()
    lathe = blinder.generate_asset("lathe", name="Vase", segments=8)
    audit("lathe")
    vase = lathe["parts"]["lathe"].data
    assert sum(1 for poly in vase.polygons if len(poly.vertices) == 4) == 24

    blinder.clear_scene()
    kept = blinder.generate_asset(
        "lathe",
        name="Kept",
        profile=[(1.0, 2.0), (1.2, 3.0), (0.8, 4.0)],
        segments=8,
        preserve_z=True,
    )
    kept_z = [float(v.co.z) for v in kept["parts"]["lathe"].data.vertices]
    assert abs(min(kept_z) - 2.0) < 1e-5, (min(kept_z), max(kept_z))
    assert abs(max(kept_z) - 4.0) < 1e-5, (min(kept_z), max(kept_z))

    blinder.clear_scene()
    opened = blinder.generate_asset(
        "lathe",
        name="OpenLathe",
        profile=[(1.0, 2.0), (1.2, 3.0), (0.8, 4.0)],
        segments=8,
        preserve_z=True,
        caps=False,
    )
    open_mesh = opened["parts"]["lathe"].data
    import bmesh
    open_bm = bmesh.new()
    open_bm.from_mesh(open_mesh)
    boundary = [edge for edge in open_bm.edges if edge.is_boundary]
    open_bm.free()
    assert len(boundary) == 16, len(boundary)
    open_z = [float(v.co.z) for v in open_mesh.vertices]
    assert abs(min(open_z) - 2.0) < 1e-5 and abs(max(open_z) - 4.0) < 1e-5, (min(open_z), max(open_z))

    blinder.clear_scene()
    sweep = blinder.generate_asset("sweep", name="Hose", radius=0.02, segments=6)
    audit("sweep")
    hose = sweep["parts"]["sweep"].data
    assert sum(1 for poly in hose.polygons if len(poly.vertices) == 4) == 18

    blinder.clear_scene()
    loft = blinder.generate_asset("loft", name="Neck")
    audit("loft")
    neck = loft["parts"]["loft"].data
    assert len(neck.polygons) == 10
    assert all(len(poly.vertices) == 4 for poly in neck.polygons)
    assert neck.uv_layers.active is not None

    def euler(mesh):
        return len(mesh.vertices) - len(mesh.edges) + len(mesh.polygons)

    blinder.clear_scene()
    tweeter = blinder.generate_asset(
        "grille", name="Tweeter", pattern="diamond", shape="disc", radius=0.04, opening=0.006, wire=0.0015, frame=0.003,
    )
    audit("grille_diamond_disc")
    disc = tweeter["parts"]["grille"].data
    radii = []
    for vertex in disc.vertices:
        radii.append((vertex.co.x ** 2 + vertex.co.y ** 2) ** 0.5)
    assert max(radii) <= 0.0401, max(radii)
    assert max(radii) > 0.038
    assert euler(disc) < 2, euler(disc)
    assert min(vertex.co.z for vertex in disc.vertices) <= 1e-6

    blinder.clear_scene()
    panel = blinder.generate_asset(
        "grille", name="Panel", pattern="square", shape="rect", width=0.08, height=0.05, opening=0.006, wire=0.0015, frame=0.0,
    )
    audit("grille_square_rect")
    sheet = panel["parts"]["grille"].data
    xs = [vertex.co.x for vertex in sheet.vertices]
    ys = [vertex.co.y for vertex in sheet.vertices]
    assert abs(max(xs) - min(xs) - 0.08) < 1e-4, (min(xs), max(xs))
    assert abs(max(ys) - min(ys) - 0.05) < 1e-4, (min(ys), max(ys))
    assert euler(sheet) < 2

    blinder.clear_scene()
    spec = {
        "schema_version": "1.0",
        "name": "Dining",
        "materials": {
            "Ceramic": {"pbr": {"base_color": [0.92, 0.9, 0.86, 1.0], "roughness": 0.28}},
        },
        "objects": [
            {
                "name": "DiningTable",
                "kind": "generator",
                "generator": "table",
                "params": {"width": 1.6, "depth": 0.9, "height": 0.75},
                "location": [0.0, 0.0, 0.0],
            },
            {
                "name": "Cup",
                "kind": "cylinder",
                "params": {"radius": 0.035, "depth": 0.09, "segments": 16},
                "location": [3.0, 0.0, 0.045],
                "material": "Ceramic",
            },
        ],
        "constraints": [
            {
                "type": "scatter_on_surface",
                "surface": "DiningTable_Top",
                "prototypes": ["Cup"],
                "count": 5,
                "seed": 7,
                "min_spacing": 0.12,
                "margin": 0.04,
                "scale_range": [0.95, 1.05],
                "prefix": "Place",
            }
        ],
    }
    compiled = blinder.compile_scene_ir(spec, clear=True)
    assert "DiningTable" in compiled["objects_created"]
    assert compiled["constraints_applied"][0]["result"]["placed_count"] > 0
    audit("scene_ir_compile")
    extracted = blinder.extract_scene_ir()
    table_entry = next(obj for obj in extracted["objects"] if obj["name"] == "DiningTable")
    assert table_entry["kind"] == "generator"
    assert table_entry["generator"] == "table"
    assert table_entry["params"]["width"] == 1.6
    assert any(obj["name"] == "Cup" and obj["kind"] == "cylinder" for obj in extracted["objects"])
    assert not any(obj["name"].startswith("Place_") for obj in extracted["objects"])
    scatter_constraints = [c for c in extracted["constraints"] if c.get("type") == "scatter_on_surface"]
    assert len(scatter_constraints) == 1
    assert scatter_constraints[0]["surface"] == "DiningTable_Top"
    assert scatter_constraints[0]["seed"] == 7
    again = blinder.compile_scene_ir(extracted, clear=True)
    assert "DiningTable" in again["objects_created"]
    assert again["constraints_applied"][0]["result"]["placed_count"] > 0
    audit("scene_ir_roundtrip")

    print("BLINDER_GENERATORS_JSON:" + json.dumps({
        "catalog": catalog["count"],
        "scatter_placed": first["placed_count"],
        "scene_scatter": compiled["constraints_applied"][0]["result"]["placed_count"],
        "roundtrip_scatter": again["constraints_applied"][0]["result"]["placed_count"],
    }))
    """
    result, elapsed = launch_script(blinder_bin, script, timeout=300)
    assert result["catalog"] == 17
    assert result["scatter_placed"] > 0
    assert result["scene_scatter"] > 0
    assert result["roundtrip_scatter"] > 0
    print(
        f"[PASS] test_parametric_generators_and_scatter ({elapsed:.3f}s): "
        f"17 generators, scatter {result['scatter_placed']}, scene IR {result['scene_scatter']}"
    )


def test_mcp_generate_scatter_and_glb(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_gen_mcp_")
    client = McpClient(blinder_bin)
    start = time.monotonic()
    try:
        client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "gen", "version": "1.0"}},
        )
        client.notify("notifications/initialized")
        names = {tool["name"] for tool in client.call("tools/list")["result"]["tools"]}
        assert "blinder_generate_asset" in names and "blinder_scatter" in names

        catalog = client.tool("blinder_generate_asset", {"action": "catalog"})
        assert catalog["count"] == 17
        kinds = {item["kind"] for item in catalog["generators"]}
        assert "beveled_enclosure" in kinds and "terrain" in kinds and "impostor" in kinds and "loft" in kinds and "grille" in kinds

        generated = client.tool(
            "blinder_generate_asset",
            {"kind": "table", "name": "McpTable", "params": {"width": 1.3, "depth": 0.75, "height": 0.74}},
        )
        assert generated["kind"] == "table"
        assert generated["root"] == "McpTable"
        assert "top" in generated["parts"] and "legs" in generated["parts"]

        client.tool(
            "blinder_compile_scene",
            {
                "clear": False,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Scatter",
                    "units": "meters",
                    "materials": {"McpProtoMat": {"pbr": {"base_color": [0.8, 0.25, 0.2, 1.0], "roughness": 0.35}}},
                    "objects": [
                        {
                            "name": "McpProto",
                            "kind": "cube",
                            "params": {"size": 0.07},
                            "location": [3.5, 0.0, 0.035],
                            "material": "McpProtoMat",
                        }
                    ],
                },
            },
        )
        scattered = client.tool(
            "blinder_scatter",
            {
                "surface": generated["parts"]["top"],
                "prototypes": ["McpProto"],
                "count": 6,
                "seed": 11,
                "min_spacing": 0.1,
                "margin": 0.03,
                "prefix": "McpScatter",
            },
        )
        assert scattered["placed_count"] > 0, scattered
        assert scattered["seed"] == 11

        spatial = client.tool("blinder_spatial_check", {})
        assert spatial["intersections"]["has_intersections"] is False, spatial["intersections"]
        assert spatial["grounding"]["all_grounded_or_supported"] is True, spatial["grounding"]
        qa = client.tool("blinder_qa_validate", {"preset": "game_realtime"})
        assert qa["passed"] is True, qa["findings"]

        glb_path = os.path.join(tmp, "table.glb")
        exported = client.tool(
            "blinder_export_asset",
            {"filepath": glb_path, "profile": "gltf_glb", "qa_preset": "game_realtime", "qa_strict": True},
        )
        assert os.path.isfile(glb_path), exported
        assert os.path.getsize(glb_path) > 500
        assert exported.get("sha256")

        api_ref = client.tool("blinder_introspect", {"kind": "api", "module": "generators", "search": "scatter"})
        fn_names = {item["name"] for item in api_ref["functions"]}
        assert "blinder.scatter_on_surface" in fn_names
        assert "GENERATORS" in api_ref["constants"]

        assert client.close() == 0
        elapsed = time.monotonic() - start
        print(
            f"[PASS] test_mcp_generate_scatter_and_glb ({elapsed:.3f}s): "
            f"scatter {scattered['placed_count']}, glb {os.path.getsize(glb_path)}B"
        )
    finally:
        client.force_close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder executable")
    args = parser.parse_args()
    blinder_bin = os.path.abspath(args.blinder)
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 1
    test_parametric_generators_and_scatter(blinder_bin)
    test_mcp_generate_scatter_and_glb(blinder_bin)
    print("[PASS] generators_test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
