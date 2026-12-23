#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Radial, tiled, combo, mirror_copy, and break_symmetry for blinder_sculpt."""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "180"],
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
        response = self.call("tools/call", {"name": name, "arguments": arguments})
        assert "result" in response, response
        result = response["result"]
        payload = json.loads(result["content"][0]["text"])
        assert result["isError"] is False, payload
        return payload

    def python(self, code: str) -> Any:
        payload = self.tool("blinder_run_python", {"code": code, "timeout_s": 180})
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


def sculpt(client: McpClient, **arguments: Any) -> dict[str, Any]:
    return client.tool("blinder_sculpt", arguments)


def digest(client: McpClient, name: str) -> str:
    return client.python(
        "import hashlib\n"
        "import numpy as np\n"
        "import blinder\n"
        f"obj = blinder.data.objects[{name!r}]\n"
        "count = len(obj.data.vertices)\n"
        "coords = np.empty((count, 3), dtype=np.float32)\n"
        "obj.data.vertices.foreach_get('co', coords.ravel())\n"
        "result = hashlib.sha256(np.ascontiguousarray(coords).tobytes()).hexdigest()\n"
    )


_TILE_MESH = r"""
import blinder

# Two cubes of width 1, centres 1 m apart on X. step_m 1 tiles one onto the other.
verts = []
faces = []
for ox in (0.0, 1.0):
    base = len(verts)
    for z in (-0.5, 0.5):
        for y in (-0.5, 0.5):
            for x in (-0.5, 0.5):
                verts.append((ox + x, y, z))
    faces.extend([
        (base + 0, base + 1, base + 3, base + 2),
        (base + 4, base + 6, base + 7, base + 5),
        (base + 0, base + 4, base + 5, base + 1),
        (base + 2, base + 3, base + 7, base + 6),
        (base + 0, base + 2, base + 6, base + 4),
        (base + 1, base + 5, base + 7, base + 3),
    ])
blinder.create_mesh("Tiles", verts, faces)
blinder.create_mesh("ComboTiles", verts, faces)
result = {"verts": len(verts)}
"""


def run(binary: str) -> None:
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = client.call("tools/list")["result"]["tools"]
        listed = next(item for item in tools if item["name"] == "blinder_sculpt")
        text = listed["description"]
        for phrase in ("radial", "tiled", "combo", "mirror_copy", "break_symmetry"):
            assert phrase in text, phrase
        assert "later" not in listed["inputSchema"]["properties"]["symmetry"]["description"]

        client.python(
            "import blinder\n"
            "blinder.clear_scene()\n"
            "blinder.create_uv_sphere('Radial', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_cube('Copy', size=1.0, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Break', segments=24, rings=12, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('BreakTwin', segments=24, rings=12, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Combo', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            + _TILE_MESH
        )

        radial = sculpt(
            client,
            object="Radial",
            symmetry={"radial": {"axis": "z", "count": 4}},
            ops=[{
                "op": "inflate",
                "amount_m": 0.04,
                "region": {"volume": {"sphere": {"center": [0.45, 0.0, 0.0], "radius": 0.18}}},
            }],
            checkpoint=False,
        )
        assert radial["ok"] is True, radial
        assert radial["stats"]["symmetry"]["kind"] == "radial", radial["stats"]
        radial_move = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "blinder.create_uv_sphere('RadialFresh', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "fresh = blinder.data.objects['RadialFresh']\n"
            "sculpted = blinder.data.objects['Radial']\n"
            "count = len(fresh.data.vertices)\n"
            "base = np.empty((count, 3), dtype=np.float64)\n"
            "now = np.empty((count, 3), dtype=np.float64)\n"
            "fresh.data.vertices.foreach_get('co', base.ravel())\n"
            "sculpted.data.vertices.foreach_get('co', now.ravel())\n"
            "delta = np.linalg.norm(now - base, axis=1)\n"
            "centers = [(0.45, 0.0, 0.0), (0.0, 0.45, 0.0), (-0.45, 0.0, 0.0), (0.0, -0.45, 0.0)]\n"
            "moved = []\n"
            "for cx, cy, cz in centers:\n"
            "    mask = np.linalg.norm(base - np.array([cx, cy, cz]), axis=1) < 0.12\n"
            "    moved.append(float(delta[mask].max()) if np.any(mask) else 0.0)\n"
            "result = {'moved': moved}\n"
        )
        print(f"radial moved={radial_move['moved']}")
        assert all(value > 0.01 for value in radial_move["moved"]), radial_move

        tiled = sculpt(
            client,
            object="Tiles",
            symmetry={"tiled": {"axes": ["x"], "step_m": 1.0, "tolerance_m": 0.01}},
            ops=[{
                "op": "inflate",
                "amount_m": 0.05,
                "region": {"volume": {"sphere": {"center": [0.0, 0.0, 0.0], "radius": 1.0}}},
            }],
            checkpoint=False,
        )
        assert tiled["ok"] is True, tiled
        assert tiled["stats"]["symmetry"]["kind"] == "tiled", tiled["stats"]
        tiled_move = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "obj = blinder.data.objects['Tiles']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float64)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "left = coords[:, 0] < 0.5\n"
            "right = coords[:, 0] > 0.5\n"
            "result = {\n"
            "    'left': float(np.abs(coords[left, 0]).max()),\n"
            "    'right': float(np.abs(coords[right, 0] - 1.0).max()),\n"
            "    'left_span': float(coords[left, 0].max() - coords[left, 0].min()),\n"
            "    'right_span': float(coords[right, 0].max() - coords[right, 0].min()),\n"
            "}\n"
        )
        print(f"tiled spans left={tiled_move['left_span']} right={tiled_move['right_span']}")
        assert tiled_move["left_span"] > 1.02, tiled_move
        assert tiled_move["right_span"] > 1.02, tiled_move

        combo = sculpt(
            client,
            object="Combo",
            symmetry={
                "combo": {
                    "mirror": {"plane": "x"},
                    "radial": {"axis": "z", "radial_count": 4},
                }
            },
            ops=[{
                "op": "inflate",
                "amount_m": 0.03,
                "region": {"volume": {"sphere": {"center": [0.35, 0.35, 0.0], "radius": 0.16}}},
            }],
            checkpoint=False,
        )
        assert combo["ok"] is True, combo
        assert combo["stats"]["symmetry"]["kind"] == "combo", combo["stats"]
        combo_move = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "blinder.create_uv_sphere('ComboFresh', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "fresh = blinder.data.objects['ComboFresh']\n"
            "sculpted = blinder.data.objects['Combo']\n"
            "count = len(fresh.data.vertices)\n"
            "base = np.empty((count, 3), dtype=np.float64)\n"
            "now = np.empty((count, 3), dtype=np.float64)\n"
            "fresh.data.vertices.foreach_get('co', base.ravel())\n"
            "sculpted.data.vertices.foreach_get('co', now.ravel())\n"
            "delta = np.linalg.norm(now - base, axis=1)\n"
            "centers = [(0.35, 0.35, 0.0), (-0.35, 0.35, 0.0), (-0.35, -0.35, 0.0), (0.35, -0.35, 0.0)]\n"
            "moved = []\n"
            "for cx, cy, cz in centers:\n"
            "    mask = np.linalg.norm(base - np.array([cx, cy, cz]), axis=1) < 0.12\n"
            "    moved.append(float(delta[mask].max()) if np.any(mask) else 0.0)\n"
            "result = {'moved': moved, 'verts': int(count)}\n"
        )
        print(f"combo moved={combo_move['moved']}")
        assert combo_move["verts"] > 0
        assert all(value > 0.008 for value in combo_move["moved"]), combo_move

        client.python(
            "import numpy as np\n"
            "import blinder\n"
            "obj = blinder.data.objects['Copy']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float64)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "coords[coords[:, 0] > 0.05, 0] += 0.04\n"
            "obj.data.vertices.foreach_set('co', np.ascontiguousarray(coords, dtype=np.float32).ravel())\n"
            "obj.data.update()\n"
            "result = True\n"
        )
        copied = sculpt(
            client,
            object="Copy",
            ops=[{"op": "mirror_copy", "plane": "x", "direction": "+to-"}],
            checkpoint=False,
        )
        assert copied["ok"] is True, copied
        report = copied["per_op"][0]["asymmetry"]
        measured = client.tool("blinder_sculpt_measure", {"object": "Copy", "symmetry": "x"})
        assert measured["ok"] is True, measured
        assert measured["symmetry"]["max_error_m"] < 1e-4, measured["symmetry"]
        assert report["after"]["max_error_m"] < 1e-4, report

        first = sculpt(
            client,
            object="Break",
            ops=[{"op": "break_symmetry", "axis": "x", "side": "positive", "amount_m": 0.01, "seed": 7}],
            checkpoint=False,
        )
        twin = sculpt(
            client,
            object="BreakTwin",
            ops=[{"op": "break_symmetry", "axis": "x", "side": "positive", "amount_m": 0.01, "seed": 7}],
            checkpoint=False,
        )
        assert first["ok"] is True and twin["ok"] is True, (first, twin)
        assert digest(client, "Break") == digest(client, "BreakTwin")
        broken = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "obj = blinder.data.objects['Break']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float64)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "pos = coords[coords[:, 0] > 0.05]\n"
            "neg = coords[coords[:, 0] < -0.05]\n"
            "result = {\n"
            "    'pos': float(np.linalg.norm(pos, axis=1).std()),\n"
            "    'neg': float(np.linalg.norm(neg, axis=1).std()),\n"
            "    'pos_mean': float(np.linalg.norm(pos, axis=1).mean()),\n"
            "    'neg_mean': float(np.linalg.norm(neg, axis=1).mean()),\n"
            "}\n"
        )
        print(
            f"break pos_std={broken['pos']:.6f} neg_std={broken['neg']:.6f} "
            f"copy_error={measured['symmetry']['max_error_m']:.8f}"
        )
        assert broken["pos"] > broken["neg"] + 1e-4, broken
        assert abs(broken["pos_mean"] - broken["neg_mean"]) > 1e-4, broken
        measured_break = client.tool("blinder_sculpt_measure", {"object": "Break", "symmetry": "x"})
        assert measured_break["symmetry"]["max_error_m"] > 0.001, measured_break["symmetry"]
    finally:
        client.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: sculpt_symmetry_ops_test.py <blinder>")
    run(sys.argv[1])
    print("[PASS] sculpt_symmetry_ops_test")
