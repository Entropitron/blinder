#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Lean-mesh sculpt: ribbed torso, then GLB and USDZ round-trip.

Drives the real binary over MCP. The fixture is a capsule under 200k triangles.
The recipe is detail_smooth (cutoff 0.045) then inflate (volume_pct 15). Export
uses blinder.export.export_asset and reimport uses blinder.import_asset, the
same path as tests/blinder/quadriflow_test.py. .glb selects gltf_glb and .usdz
selects usd_arkit.

Usage:
    python3 tests/blinder/sculpt_lean_test.py /path/to/blinder
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "ribbed_torso.py"
POSITION_TOLERANCE_M = 1e-6
UV_TOLERANCE = 1e-6


def _load_fixture():
    spec = importlib.util.spec_from_file_location("ribbed_torso", FIXTURE)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {FIXTURE}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "300"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._id = 0

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        request: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            request["params"] = params
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps(request) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise AssertionError(f"EOF waiting for {method}. STDERR:\n{stderr}")
        return json.loads(line)

    def tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        is_error, payload = self.tool_raw(name, arguments)
        assert is_error is False, payload
        return payload

    def tool_raw(self, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        response = self.call("tools/call", {"name": name, "arguments": arguments})
        assert "result" in response, response
        result = response["result"]
        payload = json.loads(result["content"][0]["text"])
        return bool(result["isError"]), payload

    def python(self, code: str, timeout_s: int = 240) -> Any:
        payload = self.tool("blinder_run_python", {"code": code, "timeout_s": timeout_s})
        assert payload["ok"] is True, payload
        return payload["result"]

    def close(self) -> None:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)


def _setup_code() -> str:
    return f"""
import importlib.util
import numpy as np
import blinder

spec = importlib.util.spec_from_file_location("ribbed_torso", {str(FIXTURE)!r})
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
built = module.build_ribbed_torso()
blinder.clear_scene()
obj = blinder.create_mesh(module.OBJECT_NAME, built["vertices"], built["faces"])
blinder.shade_smooth(obj, smooth=True)
mesh = obj.data
layer = mesh.uv_layers.new(name="UVMap")
loops = len(mesh.loops)
index = np.empty(loops, dtype=np.int32)
mesh.loops.foreach_get("vertex_index", index)
uv = np.ascontiguousarray(built["uvs"][index], dtype=np.float32)
layer.data.foreach_set("uv", uv.ravel())
group = obj.vertex_groups.new(name=module.PART_NAME)
group.add(list(range(len(mesh.vertices))), 1.0, "REPLACE")
result = {{
    "object": obj.name,
    "vertices": len(mesh.vertices),
    "triangles": len(mesh.polygons),
    "uv_layers": len(mesh.uv_layers),
}}
"""


def _roundtrip_code(glb: str, usdz: str) -> str:
    # export_asset + import_asset is the quadriflow_test.py round trip.
    # The extension picks the profile: .glb is gltf_glb, .usdz is usd_arkit.
    return f"""
import numpy as np
import blinder
from blinder.export import export_asset
from mathutils.kdtree import KDTree

def world_positions(obj):
    count = len(obj.data.vertices)
    local = np.empty((count, 3), dtype=np.float64)
    obj.data.vertices.foreach_get("co", local.ravel())
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    hom = np.concatenate([local, np.ones((count, 1))], axis=1)
    return (matrix @ hom.T).T[:, :3]

def vertex_uvs(obj):
    mesh = obj.data
    layer = mesh.uv_layers.get("UVMap") or mesh.uv_layers[0]
    loops = len(mesh.loops)
    uv = np.empty((loops, 2), dtype=np.float64)
    layer.data.foreach_get("uv", uv.ravel())
    index = np.empty(loops, dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", index)
    out = np.empty((len(mesh.vertices), 2), dtype=np.float64)
    out[index] = uv
    return out

def snapshot(obj):
    return world_positions(obj), vertex_uvs(obj)

def reimport(path):
    blinder.ops.wm.read_factory_settings(use_empty=True)
    imported = blinder.import_asset(path)
    meshes = [obj for obj in imported if obj.type == "MESH" and len(obj.data.polygons) > 0]
    assert meshes, [obj.name for obj in imported]
    return max(meshes, key=lambda obj: len(obj.data.vertices))

def compare(obj, positions, uvs):
    got = world_positions(obj)
    got_uv = vertex_uvs(obj)
    if len(got) != len(positions):
        raise AssertionError(f"vertex count {{len(got)}} != {{len(positions)}}")
    tree = KDTree(len(positions))
    for index, point in enumerate(positions):
        tree.insert((float(point[0]), float(point[1]), float(point[2])), index)
    tree.balance()
    used = np.zeros(len(positions), dtype=bool)
    max_position = 0.0
    max_uv = 0.0
    for point, uv in zip(got, got_uv):
        _co, found, distance = tree.find((float(point[0]), float(point[1]), float(point[2])))
        if found is None or used[found]:
            raise AssertionError(f"no unique source vertex within range, distance {{distance}}")
        used[found] = True
        max_position = max(max_position, float(distance))
        max_uv = max(max_uv, float(np.max(np.abs(uv - uvs[found]))))
    if not bool(used.all()):
        raise AssertionError("reimport left a source vertex unmatched")
    return {{
        "vertices": int(len(got)),
        "position_m": max_position,
        "uv": max_uv,
    }}

source_obj = blinder.data.objects["Torso"]
source_positions, source_uvs = snapshot(source_obj)
export_asset({glb!r}, targets=["Torso"], qa_enabled=False, auto_uv=False)
export_asset({usdz!r}, targets=["Torso"], qa_enabled=False, auto_uv=False)
glb_stats = compare(reimport({glb!r}), source_positions, source_uvs)
usdz_stats = compare(reimport({usdz!r}), source_positions, source_uvs)
result = {{
    "source_vertices": int(len(source_positions)),
    "glb": glb_stats,
    "usdz": usdz_stats,
}}
"""


def _band(payload: dict[str, Any], index: int) -> float:
    band = payload["band_energy"][0]["bands"][index]
    return float(band["rms_m"])


def run(binary: str) -> None:
    fixture = _load_fixture()
    built = fixture.build_ribbed_torso()
    triangles = int(built["triangles"])
    assert triangles < 200_000, triangles
    assert triangles > 0

    client = McpClient(binary)
    tmp = tempfile.mkdtemp(prefix="blinder_sculpt_lean_")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = client.call("tools/list")["result"]["tools"]
        listed = next(item for item in tools if item["name"] == "blinder_sculpt")
        text = listed["description"]
        for phrase in (
            "laplacian",
            "taubin",
            "frequency_split",
            "amount_m",
            "volume_pct",
            "keep_out",
            "dry_run",
            "cutoff 0.045",
            "volume_pct 15",
            "1-4 cm",
            "above 10 cm",
        ):
            assert phrase in text, phrase

        made = client.python(_setup_code())
        assert made["object"] == fixture.OBJECT_NAME, made
        assert made["vertices"] == int(built["vertices_count"]), made
        assert made["triangles"] == triangles, made
        assert made["uv_layers"] == 1, made

        measure_args = {
            "object": fixture.OBJECT_NAME,
            "list_fields": True,
            "measure": [{"volume": {"region": {"part": fixture.PART_NAME}}}],
            "band_energy": [{
                "region": {"part": fixture.PART_NAME},
                "cutoff_m": fixture.LONG_BAND_M[0],
                "bands_m": [list(fixture.RIB_BAND_M), list(fixture.LONG_BAND_M)],
            }],
        }
        before = client.tool("blinder_sculpt_measure", measure_args)
        assert before["ok"] is True, before
        assert "torso" in before["fields"]["vertex_groups"], before["fields"]
        assert before["mesh"]["closed"] is True, before["mesh"]
        assert before["mesh"]["triangles"] == triangles, before["mesh"]
        rib_before = _band(before, 0)
        long_before = _band(before, 1)
        volume_before = float(before["measure"][0]["value"])
        assert before["measure"][0]["kind"] == "volume"
        assert before["measure"][0]["volume_valid"] is True, before["measure"]
        assert rib_before > 0.0 and long_before > 0.0, (rib_before, long_before)

        sculpted = client.tool(
            "blinder_sculpt",
            {
                "object": fixture.OBJECT_NAME,
                "checkpoint": False,
                "ops": [
                    {
                        "op": "detail_smooth",
                        "method": "frequency_split",
                        "cutoff": fixture.DETAIL_CUTOFF_M,
                        "strength": 1,
                    },
                    {"op": "inflate", "volume_pct": fixture.INFLATE_VOLUME_PCT},
                ],
            },
        )
        assert sculpted["ok"] is True and sculpted["committed"] is True, sculpted
        assert sculpted["stats"]["foldovers"]["new"] == 0, sculpted["stats"]["foldovers"]
        assert all(item["guard"] != "foldover" for item in sculpted["guards"]["tripped"]), sculpted["guards"]

        after = client.tool("blinder_sculpt_measure", measure_args)
        assert after["ok"] is True, after
        rib_after = _band(after, 0)
        long_after = _band(after, 1)
        volume_after = float(after["measure"][0]["value"])
        assert after["measure"][0]["volume_valid"] is True, after["measure"]
        rib_drop = 1.0 - rib_after / rib_before
        long_ratio = long_after / long_before
        volume_ratio = volume_after / volume_before
        assert rib_drop >= 0.80, (rib_before, rib_after, rib_drop)
        assert abs(long_ratio - 1.0) <= 0.05, (long_before, long_after, long_ratio)
        assert abs(volume_ratio - 1.15) <= 0.01, (volume_before, volume_after, volume_ratio)

        glb = os.path.join(tmp, "torso.glb")
        usdz = os.path.join(tmp, "torso.usdz")
        trip = client.python(_roundtrip_code(glb, usdz))
        for label in ("glb", "usdz"):
            stats = trip[label]
            assert stats["vertices"] == trip["source_vertices"] == made["vertices"], trip
            assert stats["position_m"] <= POSITION_TOLERANCE_M, (label, stats)
            assert stats["uv"] <= UV_TOLERANCE, (label, stats)

        print(
            f"[PASS] sculpt_lean triangles {triangles}"
            f" rib_drop {rib_drop:.3f}"
            f" long_ratio {long_ratio:.3f}"
            f" volume_ratio {volume_ratio:.4f}"
            f" glb_m {trip['glb']['position_m']:.3e}"
            f" usdz_m {trip['usdz']['position_m']:.3e}"
        )
    finally:
        client.close()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: sculpt_lean_test.py <blinder>")
    run(sys.argv[1])
