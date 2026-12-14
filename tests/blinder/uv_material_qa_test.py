#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Material-aware UV diagnostics, local repair, and validate CLI flags.

Usage:
    python3 tests/blinder/uv_material_qa_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
from typing import Any


RPC_TIMEOUT_S = 600.0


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

    def tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments})
        if "result" not in resp:
            raise AssertionError(f"{name} failed: {resp}\n{''.join(self._stderr)}")
        result = resp["result"]
        result["data"] = json.loads(result["content"][0]["text"])
        return result

    def close(self) -> None:
        if self.proc.poll() is None:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
            self.proc.wait(timeout=30)


def _ok(reply: dict[str, Any], label: str) -> dict[str, Any]:
    assert reply["isError"] is False, f"{label}: {reply['data']}"
    data = reply["data"]
    assert isinstance(data, dict), data
    return data


def _python(client: StdioJsonRpcClient, code: str, label: str, timeout_s: float = 180.0) -> Any:
    data = _ok(client.tool("blinder_run_python", {"code": code, "timeout_s": timeout_s}), label)
    assert data.get("ok") is True, data
    return data.get("result")


def _codes(report: dict[str, Any]) -> list[str]:
    return [item["code"] for item in report.get("findings", [])]


def _run(blinder_bin: str, args: list[str], timeout: int = 600) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def _extract_json(stdout: str) -> dict[str, Any]:
    for line in reversed(stdout.splitlines()):
        stripped = line.strip()
        if not stripped.startswith("{") or not stripped.endswith("}"):
            continue
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and "command" in payload:
            return payload
    raise AssertionError(f"No CLI JSON object on stdout.\nSTDOUT:\n{stdout}")


def _quad_mesh_code(name: str, materials: list[str], faces: list[dict[str, Any]], uv1_scale: float | None) -> str:
    payload = json.dumps({"name": name, "materials": materials, "faces": faces, "uv1_scale": uv1_scale})
    return f"""
import bmesh
import blinder
import json
spec = json.loads({payload!r})
mesh = blinder.data.meshes.new(spec["name"])
obj = blinder.data.objects.new(spec["name"], mesh)
blinder.context.scene.collection.objects.link(obj)
for mat_name in spec["materials"]:
    mat = blinder.data.materials.new(mat_name)
    mat.use_nodes = True
    mesh.materials.append(mat)
bm = bmesh.new()
uv = bm.loops.layers.uv.new("UVMap")
uv1 = None
if spec["uv1_scale"]:
    uv1 = bm.loops.layers.uv.new("UV1")
for index, face_spec in enumerate(spec["faces"]):
    origin = face_spec["origin"]
    size = face_spec.get("size", 1.0)
    x, y, z = origin
    if face_spec["corners"] and len(face_spec["corners"]) == 3:
        verts = [bm.verts.new((x, y, z)), bm.verts.new((x + size, y, z)), bm.verts.new((x, y + size, z))]
    else:
        verts = [
            bm.verts.new((x, y, z)),
            bm.verts.new((x + size, y, z)),
            bm.verts.new((x + size, y + size, z)),
            bm.verts.new((x, y + size, z)),
        ]
    face = bm.faces.new(verts)
    face.material_index = int(face_spec["material"])
    for loop, coord in zip(face.loops, face_spec["corners"]):
        loop[uv].uv = (float(coord[0]), float(coord[1]))
        if uv1 is not None:
            scale = float(spec["uv1_scale"])
            loop[uv1].uv = (float(coord[0]) * scale, float(coord[1]) * scale)
bm.normal_update()
bm.to_mesh(mesh)
bm.free()
mesh.uv_layers.active = mesh.uv_layers["UVMap"]
mesh.update()
result = {{"name": obj.name, "faces": len(mesh.polygons), "materials": [slot.name for slot in obj.material_slots]}}
"""


def _read_uvs_code(name: str) -> str:
    return f"""
import blinder
mesh = blinder.data.objects[{name!r}].data
def grab(layer_name):
    layer = mesh.uv_layers[layer_name]
    faces = []
    for poly in mesh.polygons:
        loops = []
        for loop_index in poly.loop_indices:
            uv = layer.data[loop_index].uv
            loops.append([round(float(uv.x), 5), round(float(uv.y), 5)])
        faces.append(loops)
    return faces
result = {{"UVMap": grab("UVMap"), "UV1": grab("UV1")}}
"""


def _close(a: list[list[float]], b: list[list[float]], tol: float = 1e-4) -> bool:
    if len(a) != len(b):
        return False
    for left, right in zip(a, b):
        if abs(left[0] - right[0]) > tol or abs(left[1] - right[1]) > tol:
            return False
    return True


def _assert_material_entry(entry: dict[str, Any], label: str) -> None:
    for key in (
        "face_count",
        "island_count",
        "uv_coverage_pct",
        "overlapping_uv_faces",
        "exact_stack_faces",
        "unintentional_overlap_faces",
        "offending_faces",
        "offending_faces_truncated",
        "offending_islands",
        "overlap_area",
        "stretch",
        "texel_density",
        "out_of_unit_square",
        "tiled",
        "material",
        "material_index",
    ):
        assert key in entry, f"{label} missing {key}: {sorted(entry)}"


def test_material_uv_qa(blinder_bin: str) -> None:
    client = StdioJsonRpcClient(blinder_bin)
    try:
        init = client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "uv-material", "version": "1"}},
        )
        assert "result" in init, init
        client.call("notifications/initialized", notify=True)
        tools = client.call("tools/list")["result"]["tools"]
        uv_schema = next(tool for tool in tools if tool["name"] == "blinder_uv")
        qa_schema = next(tool for tool in tools if tool["name"] == "blinder_qa_validate")
        actions = uv_schema["inputSchema"]["properties"]["action"]["enum"]
        for action in ("repack_local", "repair_overlaps", "set_material_density"):
            assert action in actions, actions
        for key in ("material_slots", "face_indices", "island_ids", "material_densities", "allow_exact_uv_stacks"):
            assert key in uv_schema["inputSchema"]["properties"], key
        for key in (
            "allow_exact_uv_stacks",
            "cross_material_uv_overlaps",
            "max_uv_stretch",
            "max_texel_density_spread",
            "per_material_texel_density",
        ):
            assert key in qa_schema["inputSchema"]["properties"], key
        assert uv_schema["inputSchema"]["additionalProperties"] is False
        assert qa_schema["inputSchema"]["additionalProperties"] is False

        _ok(client.tool("blinder_scene_reset", {}), "reset")
        full = [[0, 0], [1, 0], [1, 1], [0, 1]]
        made = _python(
            client,
            _quad_mesh_code(
                "Atlases",
                ["Head", "Body"],
                [
                    {"origin": [0, 0, 0], "material": 0, "corners": full},
                    {"origin": [3, 0, 0], "material": 1, "corners": full},
                ],
                None,
            ),
            "atlases",
        )
        assert made["faces"] == 2, made
        inspected = _ok(client.tool("blinder_inspect_mesh", {"name": "Atlases", "evaluated": False}), "atlas inspect")
        uvs = inspected["uvs"]
        for key in ("overlapping_uv_faces", "stretch", "texel_density", "zero_area_uv_faces", "out_of_unit_square"):
            assert key in uvs, uvs
        assert uvs["overlapping_uv_faces"] == 0, uvs
        assert uvs["unintentional_overlap_faces"] == 0, uvs
        assert uvs["cross_material_overlap_faces"] == 2, uvs
        assert uvs["uv_coverage_pct"] == 100.0, uvs
        by_material = uvs["by_material"]
        assert set(by_material) == {"Head", "Body"}, by_material
        for name, entry in by_material.items():
            _assert_material_entry(entry, name)
            assert entry["uv_coverage_pct"] == 100.0, entry
            assert entry["overlapping_uv_faces"] == 0, entry
            assert entry["face_count"] == 1, entry
        quiet = _ok(
            client.tool(
                "blinder_qa_validate",
                {
                    "targets": ["Atlases"],
                    "preset": "raw_mesh",
                    "evaluated": False,
                    "cross_material_uv_overlaps": False,
                    "rules": {"disallow_overlapping_uvs": "error"},
                },
            ),
            "qa separate atlases",
        )
        assert "overlapping_uvs" not in _codes(quiet), quiet["findings"]
        shared = _ok(
            client.tool(
                "blinder_qa_validate",
                {
                    "targets": ["Atlases"],
                    "preset": "raw_mesh",
                    "evaluated": False,
                    "cross_material_uv_overlaps": True,
                    "rules": {"disallow_overlapping_uvs": "warning"},
                },
            ),
            "qa cross material",
        )
        assert "overlapping_uvs" in _codes(shared), shared["findings"]

        head_before = _python(
            client,
            """
import blinder
mesh = blinder.data.objects['Atlases'].data
layer = mesh.uv_layers['UVMap']
faces = []
for poly in mesh.polygons:
    loops = []
    for loop_index in poly.loop_indices:
        uv = layer.data[loop_index].uv
        loops.append([round(float(uv.x), 5), round(float(uv.y), 5)])
    faces.append({"material": int(poly.material_index), "uv": loops})
result = faces
""",
            "atlas uvs",
        )
        scoped = _ok(
            client.tool(
                "blinder_uv",
                {
                    "action": "texel_density",
                    "target": "Atlases",
                    "material_slots": ["Body"],
                    "density": 64,
                    "texture_size": 1024,
                },
            ),
            "scoped density",
        )
        assert scoped["action"] == "texel_density", scoped
        head_after = _python(
            client,
            """
import blinder
mesh = blinder.data.objects['Atlases'].data
layer = mesh.uv_layers['UVMap']
faces = []
for poly in mesh.polygons:
    loops = []
    for loop_index in poly.loop_indices:
        uv = layer.data[loop_index].uv
        loops.append([round(float(uv.x), 5), round(float(uv.y), 5)])
    faces.append({"material": int(poly.material_index), "uv": loops})
result = faces
""",
            "atlas uvs after scope",
        )
        assert _close(head_before[0]["uv"], head_after[0]["uv"]), (head_before, head_after)
        assert not _close(head_before[1]["uv"], head_after[1]["uv"]), head_after

        packed = _ok(
            client.tool(
                "blinder_uv",
                {
                    "action": "pack",
                    "target": "Atlases",
                    "island_ids": [0],
                    "margin": 0.0,
                    "rotate": False,
                    "scale": False,
                },
            ),
            "scoped pack",
        )
        assert packed["action"] == "pack", packed
        head_packed = _python(
            client,
            """
import blinder
mesh = blinder.data.objects['Atlases'].data
layer = mesh.uv_layers['UVMap']
faces = []
for poly in mesh.polygons:
    loops = []
    for loop_index in poly.loop_indices:
        uv = layer.data[loop_index].uv
        loops.append([round(float(uv.x), 5), round(float(uv.y), 5)])
    faces.append(loops)
result = faces
""",
            "after island pack",
        )
        assert _close(head_after[1]["uv"], head_packed[1]), (head_after, head_packed)

        rejected = client.tool(
            "blinder_uv",
            {"action": "smart_project", "target": "Atlases", "face_indices": [0]},
        )
        assert rejected["isError"] is True, rejected

        densities = _ok(
            client.tool(
                "blinder_uv",
                {
                    "action": "set_material_density",
                    "target": "Atlases",
                    "material_densities": {"Head": 2048, "Body": 128},
                    "texture_size": 1024,
                    "repack": False,
                },
            ),
            "set material density",
        )
        assert densities["action"] == "set_material_density", densities
        head_density = float(densities["materials"]["Head"]["after"]["median"])
        body_density = float(densities["materials"]["Body"]["after"]["median"])
        assert abs(head_density - 2048.0) / 2048.0 < 0.05, densities
        assert abs(body_density - 128.0) / 128.0 < 0.05, densities
        per_material = _ok(
            client.tool(
                "blinder_qa_validate",
                {
                    "targets": ["Atlases"],
                    "preset": "raw_mesh",
                    "evaluated": False,
                    "per_material_texel_density": True,
                    "max_texel_density_spread": 8.0,
                    "rules": {"disallow_texel_density_spread": "warning"},
                },
            ),
            "per material density",
        )
        assert "texel_density_spread" not in _codes(per_material), per_material["findings"]
        global_density = _ok(
            client.tool(
                "blinder_qa_validate",
                {
                    "targets": ["Atlases"],
                    "preset": "raw_mesh",
                    "evaluated": False,
                    "per_material_texel_density": False,
                    "max_texel_density_spread": 8.0,
                    "rules": {"disallow_texel_density_spread": "warning"},
                },
            ),
            "global density",
        )
        assert "texel_density_spread" in _codes(global_density), global_density["findings"]

        tri = [[0.1, 0.1], [0.7, 0.15], [0.2, 0.8]]
        mid_u = (0.1 + 0.7) * 0.5
        mirror = [[mid_u * 2.0 - u, v] for u, v in tri]
        _python(
            client,
            _quad_mesh_code(
                "Stacks",
                ["Teeth"],
                [
                    {"origin": [0, 0, 0], "material": 0, "corners": tri},
                    {"origin": [2, 0, 0], "material": 0, "corners": tri},
                    {"origin": [4, 0, 0], "material": 0, "corners": mirror},
                    {"origin": [6, 0, 0], "material": 0, "corners": mirror},
                ],
                None,
            ),
            "stacks",
        )
        stacked = _ok(client.tool("blinder_inspect_mesh", {"name": "Stacks", "evaluated": False}), "stack inspect")
        assert stacked["uvs"]["exact_stack_faces"] == 4, stacked["uvs"]
        assert stacked["uvs"]["unintentional_overlap_faces"] == 0, stacked["uvs"]
        assert stacked["uvs"]["overlapping_uv_faces"] == 0, stacked["uvs"]
        teeth = stacked["uvs"]["by_material"]["Teeth"]
        assert teeth["exact_stack_faces"] == 4, teeth
        assert teeth["unintentional_overlap_faces"] == 0, teeth
        allowed = _ok(
            client.tool(
                "blinder_qa_validate",
                {
                    "targets": ["Stacks"],
                    "preset": "raw_mesh",
                    "evaluated": False,
                    "allow_exact_uv_stacks": True,
                    "rules": {"disallow_overlapping_uvs": "error"},
                },
            ),
            "stacks allowed",
        )
        assert "overlapping_uvs" not in _codes(allowed), allowed["findings"]
        assert allowed["uv_options"]["allow_exact_uv_stacks"] is True, allowed["uv_options"]
        denied = _ok(
            client.tool(
                "blinder_qa_validate",
                {
                    "targets": ["Stacks"],
                    "preset": "raw_mesh",
                    "evaluated": False,
                    "allow_exact_uv_stacks": False,
                    "rules": {"disallow_overlapping_uvs": "error"},
                },
            ),
            "stacks denied",
        )
        assert denied["passed"] is False, denied
        assert "overlapping_uvs" in _codes(denied), denied["findings"]
        stack_finding = next(item for item in denied["findings"] if item["code"] == "overlapping_uvs")
        assert stack_finding["details"]["exact_stack_faces"] == 4, stack_finding
        assert stack_finding["details"]["material"] == "Teeth", stack_finding

        skin_a = [[0, 0], [0.6, 0], [0.6, 0.6], [0, 0.6]]
        skin_b = [[0.4, 0.4], [1, 0.4], [1, 1], [0.4, 1]]
        cloth = [[0.05, 0.05], [0.25, 0.05], [0.25, 0.3], [0.05, 0.3]]
        _python(
            client,
            _quad_mesh_code(
                "Overlap",
                ["Skin", "Cloth"],
                [
                    {"origin": [0, 0, 0], "material": 0, "corners": skin_a},
                    {"origin": [3, 0, 0], "material": 0, "corners": skin_b},
                    {"origin": [6, 0, 0], "material": 1, "corners": cloth},
                ],
                8,
            ),
            "overlap mesh",
        )
        before_uv = _python(client, _read_uvs_code("Overlap"), "overlap uvs")
        overlap = _ok(client.tool("blinder_inspect_mesh", {"name": "Overlap", "evaluated": False}), "overlap inspect")
        assert overlap["uvs"]["overlapping_uv_faces"] == 2, overlap["uvs"]
        assert overlap["uvs"]["unintentional_overlap_faces"] == 2, overlap["uvs"]
        skin = overlap["uvs"]["by_material"]["Skin"]
        _assert_material_entry(skin, "Skin")
        assert skin["offending_faces"] == [0, 1], skin
        assert skin["offending_faces_truncated"] is False, skin
        assert abs(float(skin["overlap_area"]) - 0.04) < 0.005, skin
        cloth_entry = overlap["uvs"]["by_material"]["Cloth"]
        assert cloth_entry["overlapping_uv_faces"] == 0, cloth_entry
        layers = overlap["uvs"]["by_layer"]
        assert layers["UVMap"]["role"] == "atlas", layers["UVMap"]
        assert layers["UVMap"]["unit_square_enforced"] is True, layers["UVMap"]
        assert layers["UV1"]["tiled"] is True, layers["UV1"]
        assert layers["UV1"]["unit_square_enforced"] is False, layers["UV1"]
        assert overlap["uvs"]["out_of_unit_square"] is False, overlap["uvs"]
        unit = _ok(
            client.tool(
                "blinder_qa_validate",
                {
                    "targets": ["Overlap"],
                    "preset": "raw_mesh",
                    "evaluated": False,
                    "rules": {"require_uv_in_unit_square": "error"},
                },
            ),
            "tiled uv1 allowed",
        )
        assert "uv_out_of_unit_square" not in _codes(unit), unit["findings"]

        repaired = _ok(
            client.tool(
                "blinder_uv",
                {
                    "action": "repair_overlaps",
                    "target": "Overlap",
                    "allow_exact_uv_stacks": True,
                    "margin": 0.02,
                },
            ),
            "repair",
        )
        assert repaired["before_overlaps"] == 2, repaired
        assert repaired["after_overlaps"] == 0, repaired
        assert repaired["repaired_faces"] == [0, 1], repaired
        assert "Skin" in repaired["repaired_materials"], repaired
        after_repair = _python(client, _read_uvs_code("Overlap"), "after repair")
        assert _close(before_uv["UVMap"][2], after_repair["UVMap"][2]), (before_uv, after_repair)
        assert before_uv["UV1"] == after_repair["UV1"], (before_uv["UV1"], after_repair["UV1"])
        assert not _close(before_uv["UVMap"][0], after_repair["UVMap"][0]), after_repair["UVMap"][0]
        cleared = _ok(client.tool("blinder_inspect_mesh", {"name": "Overlap", "evaluated": False}), "repaired inspect")
        assert cleared["uvs"]["by_material"]["Skin"]["overlapping_uv_faces"] == 0, cleared["uvs"]

        _python(
            client,
            _quad_mesh_code(
                "Repack",
                ["RepackSkin", "RepackCloth"],
                [
                    {"origin": [0, 0, 0], "material": 0, "corners": skin_a},
                    {"origin": [3, 0, 0], "material": 0, "corners": skin_b},
                    {"origin": [6, 0, 0], "material": 1, "corners": cloth},
                ],
                8,
            ),
            "repack mesh",
        )
        before_repack = _python(client, _read_uvs_code("Repack"), "before repack")
        local = _ok(
            client.tool(
                "blinder_uv",
                {
                    "action": "repack_local",
                    "target": "Repack",
                    "material_slots": ["RepackSkin"],
                    "margin": 0.02,
                },
            ),
            "repack local",
        )
        assert local["action"] == "repack_local", local
        assert local["before_overlaps"] == 2, local
        assert local["after_overlaps"] == 0, local
        after_repack = _python(client, _read_uvs_code("Repack"), "after repack")
        assert _close(before_repack["UVMap"][2], after_repack["UVMap"][2]), after_repack
        assert before_repack["UV1"] == after_repack["UV1"], after_repack["UV1"]
        repacked = _ok(client.tool("blinder_inspect_mesh", {"name": "Repack", "evaluated": False}), "repack inspect")
        assert repacked["uvs"]["by_material"]["RepackSkin"]["offending_faces"] == [], repacked["uvs"]["by_material"]["RepackSkin"]

        print("[PASS] material UV diagnostics, stacks, repair, density, and MCP schema")
    finally:
        client.close()


def _scaled_scene(path: str) -> None:
    spec = {
        "schema_version": "1.0",
        "name": "ScaledCube",
        "units": "meters",
        "materials": {
            "Mat": {"pbr": {"base_color": [0.2, 0.45, 0.8, 1.0], "roughness": 0.4, "metallic": 0.0}},
        },
        "objects": [
            {
                "name": "Box",
                "kind": "cube",
                "params": {"size": 1.0},
                "location": [0.0, 0.0, 0.5],
                "scale": [2.0, 2.0, 2.0],
                "uv_project": "smart",
                "material": "Mat",
            }
        ],
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(spec, handle)


def test_validate_cli(blinder_bin: str) -> None:
    help_proc = _run(blinder_bin, ["-c", "validate", "--help"])
    assert help_proc.returncode == 0, help_proc.stderr
    for flag in (
        "--max-triangles",
        "--max-vertices",
        "--max-material-slots",
        "--rule",
        "--allow-exact-uv-stacks",
        "--no-allow-exact-uv-stacks",
        "--cross-material-uv-overlaps",
        "--fail-on-warnings",
    ):
        assert flag in help_proc.stdout, help_proc.stdout

    tmp = tempfile.mkdtemp(prefix="blinder_uv_qa_")
    scene = os.path.join(tmp, "scaled.blinder.json")
    _scaled_scene(scene)
    warned = _run(
        blinder_bin,
        ["-c", "validate", scene, "--preset", "game_realtime", "--fail-on-warnings", "--json"],
    )
    warned_payload = _extract_json(warned.stdout)
    assert warned.returncode == 1, warned_payload
    assert warned_payload["qa"]["summary"]["warning_count"] > 0, warned_payload["qa"]["findings"]
    assert any(item["code"] == "unapplied_scale" for item in warned_payload["qa"]["findings"]), warned_payload["qa"]["findings"]

    ruled = _run(
        blinder_bin,
        [
            "-c",
            "validate",
            scene,
            "--preset",
            "game_realtime",
            "--rule",
            "disallow_unapplied_scale=none",
            "--no-allow-exact-uv-stacks",
            "--cross-material-uv-overlaps",
            "--json",
        ],
    )
    ruled_payload = _extract_json(ruled.stdout)
    assert ruled.returncode == 0, ruled_payload
    assert "unapplied_scale" not in _codes(ruled_payload["qa"]), ruled_payload["qa"]["findings"]
    options = ruled_payload["qa"]["uv_options"]
    assert options["allow_exact_uv_stacks"] is False, options
    assert options["cross_material_uv_overlaps"] is True, options

    client = StdioJsonRpcClient(blinder_bin)
    glb = os.path.join(tmp, "budget.glb")
    try:
        init = client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "uv-budget", "version": "1"}},
        )
        assert "result" in init, init
        client.call("notifications/initialized", notify=True)
        _ok(client.tool("blinder_scene_reset", {}), "budget reset")
        built = _python(
            client,
            f"""
import math
import bmesh
import blinder
from blinder.export import export_asset
mesh = blinder.data.meshes.new("Budget")
obj = blinder.data.objects.new("Budget", mesh)
blinder.context.scene.collection.objects.link(obj)
for mat_name in ("Body", "Trim"):
    mat = blinder.data.materials.new(mat_name)
    mat.use_nodes = True
    mesh.materials.append(mat)
bm = bmesh.new()
bmesh.ops.create_cube(bm, size=1.0)
bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=92, use_grid_fill=True)
bm.faces.ensure_lookup_table()
bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
for face in bm.faces:
    face.material_index = 0 if face.index % 2 == 0 else 1
uv = bm.loops.layers.uv.new("UVMap")
count = len(bm.faces)
grid = math.ceil(math.sqrt(count))
cell = 1.0 / grid
sides = set()
for face in bm.faces:
    sides.add(len(face.verts))
    x = (face.index % grid) * cell
    y = (face.index // grid) * cell
    coords = ((x, y), (x + cell, y), (x + cell, y + cell), (x, y + cell))
    for loop, coord in zip(face.loops, coords):
        loop[uv].uv = coord
triangles = sum(max(len(face.verts) - 2, 0) for face in bm.faces)
bm.to_mesh(mesh)
bm.free()
mesh.uv_layers.active = mesh.uv_layers["UVMap"]
mesh.update()
written = export_asset({glb!r}, profile="gltf_glb", targets=["Budget"], qa_enabled=False, auto_uv=False)
result = {{"triangles": triangles, "sides": sorted(sides), "filepath": written.get("filepath"), "bytes": written.get("byte_size")}}
""",
            "budget mesh",
            timeout_s=300.0,
        )
        assert built["triangles"] > 100000, built
        assert built["triangles"] <= 150000, built
        assert built["sides"] == [4], built
        assert os.path.isfile(glb) and os.path.getsize(glb) > 1000, built
    finally:
        client.close()

    over = _run(blinder_bin, ["-c", "validate", glb, "--preset", "game_realtime", "--json"], timeout=600)
    over_payload = _extract_json(over.stdout)
    assert any(item["code"] == "triangle_budget_exceeded" for item in over_payload["qa"]["findings"]), over_payload["qa"]["findings"]

    clean = _run(
        blinder_bin,
        ["-c", "validate", glb, "--preset", "game_realtime", "--max-triangles", "150000", "--json"],
        timeout=600,
    )
    clean_payload = _extract_json(clean.stdout)
    summary = clean_payload["qa"]["summary"]
    assert summary["total_triangles"] > 100000, summary
    assert summary["warning_count"] == 0, clean_payload["qa"]["findings"]
    assert summary["error_count"] == 0, clean_payload["qa"]["findings"]
    assert clean_payload["qa"]["checks"]["limits"]["max_triangles"] == 150000, clean_payload["qa"]["checks"]
    assert clean.returncode == 0, clean_payload
    print("[PASS] validate CLI budgets, rules, and UV flags")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: missing {args.blinder_bin}", file=sys.stderr)
        return 2
    test_material_uv_qa(args.blinder_bin)
    test_validate_cli(args.blinder_bin)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
