#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for blinder_sculpt symmetry and symmetrize.

Symmetry mirrors the region field, then the op runs. symmetrize moves
matched vertices and reports max and mean asymmetry before and after.
"""

from __future__ import annotations

import json
import math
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
        is_error, payload = self.tool_raw(name, arguments)
        assert is_error is False, payload
        return payload

    def tool_raw(self, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        response = self.call("tools/call", {"name": name, "arguments": arguments})
        assert "result" in response, response
        result = response["result"]
        payload = json.loads(result["content"][0]["text"])
        return bool(result["isError"]), payload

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


def _angle_deg(normal: list[float], expected: tuple[float, float, float]) -> float:
    dot = abs(sum(float(a) * float(b) for a, b in zip(normal, expected)))
    length = math.sqrt(sum(float(item) * float(item) for item in normal))
    expect_length = math.sqrt(sum(item * item for item in expected))
    cosine = min(1.0, max(0.0, dot / (length * expect_length)))
    return math.degrees(math.acos(cosine))


def run(binary: str) -> None:
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = client.call("tools/list")["result"]["tools"]
        listed = next(item for item in tools if item["name"] == "blinder_sculpt")
        text = listed["description"]
        for phrase in ("symmetrize", "auto_x", "copy_left_to_right", "unmatched", "radial"):
            assert phrase in text, phrase
        assert "symmetry" in listed["inputSchema"]["properties"]
        assert listed["inputSchema"]["additionalProperties"] is False

        client.python(
            "import blinder\n"
            "blinder.clear_scene()\n"
            "blinder.create_uv_sphere('Mirror', segments=64, rings=32, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Outside', segments=64, rings=32, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('CopyField', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Omit', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Dry', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Auto', segments=48, rings=24, radius=1.0, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Unmatched', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('SymBoth', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('SymCopy', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('BadKey', segments=16, rings=8, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Radial', segments=16, rings=8, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('LaterOp', segments=16, rings=8, radius=0.5, calc_uvs=False)\n"
            "result = True\n"
        )
        turned = client.python(
            "import math\n"
            "import numpy as np\n"
            "import blinder\n"
            "obj = blinder.data.objects['Auto']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float64)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "coords[:, 0] *= 0.30\n"
            "coords[:, 1] *= 0.90\n"
            "coords[:, 2] *= 0.50\n"
            "target = np.array([0.10, 0.20, 0.10])\n"
            "dent = int(np.argmin(np.linalg.norm(coords - target, axis=1)))\n"
            "coords[dent, 2] += 0.0003\n"
            "angle = math.radians(20.0)\n"
            "cosine, sine = math.cos(angle), math.sin(angle)\n"
            "x = coords[:, 0].copy()\n"
            "y = coords[:, 1].copy()\n"
            "coords[:, 0] = cosine * x - sine * y\n"
            "coords[:, 1] = sine * x + cosine * y\n"
            "obj.data.vertices.foreach_set('co', np.ascontiguousarray(coords, dtype=np.float32).ravel())\n"
            "obj.data.update()\n"
            "result = {'normal': [cosine, sine, 0.0], 'vertices': int(count)}\n"
        )
        client.python(
            "import numpy as np\n"
            "import blinder\n"
            "def nudge(name, sign):\n"
            "    obj = blinder.data.objects[name]\n"
            "    count = len(obj.data.vertices)\n"
            "    coords = np.empty((count, 3), dtype=np.float64)\n"
            "    obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "    if sign > 0:\n"
            "        mask = coords[:, 0] > 0.02\n"
            "        coords[mask, 0] += 0.0004\n"
            "    else:\n"
            "        mask = coords[:, 0] < -0.02\n"
            "        coords[mask, 0] -= 0.0004\n"
            "    obj.data.vertices.foreach_set('co', np.ascontiguousarray(coords, dtype=np.float32).ravel())\n"
            "    obj.data.update()\n"
            "    return int(mask.sum())\n"
            "unmatched = blinder.data.objects['Unmatched']\n"
            "count = len(unmatched.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float64)\n"
            "unmatched.data.vertices.foreach_get('co', coords.ravel())\n"
            "index = int(np.argmin(np.abs(coords[:, 0] - 0.2)))\n"
            "coords[index, 0] += 0.005\n"
            "unmatched.data.vertices.foreach_set('co', np.ascontiguousarray(coords, dtype=np.float32).ravel())\n"
            "unmatched.data.update()\n"
            "result = {\n"
            "    'both': nudge('SymBoth', 1),\n"
            "    'copy': nudge('SymCopy', -1),\n"
            "    'shift_m': 0.005,\n"
            "}\n"
        )

        positive = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "obj = blinder.data.objects['Mirror']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float64)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "index = int(np.argmax(coords[:, 0]))\n"
            "result = {'index': index, 'position': [float(item) for item in coords[index]]}\n"
        )
        mirrored = sculpt(
            client,
            object="Mirror",
            symmetry="x",
            ops=[{
                "op": "inflate",
                "amount_m": 0.01,
                "region": {"volume": {"half_space": {"point": [0, 0, 0], "normal": [1, 0, 0]}}},
            }],
            checkpoint=False,
        )
        assert mirrored["ok"] is True and mirrored["committed"] is True, mirrored
        assert mirrored["stats"]["symmetry"]["unmatched"] == 0, mirrored["stats"]["symmetry"]
        assert mirrored["stats"]["symmetry"]["plane"]["normal"][0] > 0.99
        measured = client.tool("blinder_sculpt_measure", {"object": "Mirror", "symmetry": "x"})
        assert measured["ok"] is True, measured
        assert measured["symmetry"]["max_error_m"] < 0.0001, measured["symmetry"]
        moved = client.python(
            "import numpy as np\n"
            "import blinder\n"
            f"index = {positive['index']}\n"
            "obj = blinder.data.objects['Mirror']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float64)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            f"before = np.array({positive['position']!r}, dtype=np.float64)\n"
            "result = {'delta': float(np.linalg.norm(coords[index] - before))}\n"
        )
        assert moved["delta"] > 0.005, moved

        found = sculpt(
            client,
            object="Auto",
            symmetry="auto_x",
            ops=[{"op": "inflate", "amount_m": 0.01, "strength": 0}],
            checkpoint=False,
        )
        assert found["ok"] is True, found
        normal = found["stats"]["symmetry"]["plane"]["normal"]
        angle = _angle_deg(normal, tuple(turned["normal"]))
        axis_angle = _angle_deg(normal, (1.0, 0.0, 0.0))
        assert angle < 1.0, (angle, normal, turned["normal"])
        assert axis_angle > 10.0, (axis_angle, normal)

        unmatched_before = digest(client, "Unmatched")
        unmatched = sculpt(
            client,
            object="Unmatched",
            symmetry="x",
            ops=[{"op": "inflate", "amount_m": 0.01, "strength": 0}],
            checkpoint=False,
        )
        assert unmatched["ok"] is True, unmatched
        assert isinstance(unmatched["stats"]["symmetry"]["unmatched"], int)
        assert unmatched["stats"]["symmetry"]["unmatched"] >= 1, unmatched["stats"]["symmetry"]
        assert digest(client, "Unmatched") == unmatched_before

        plane = {"point": [0, 0, 0], "normal": [1, 0, 0]}
        both = sculpt(
            client,
            object="SymBoth",
            ops=[{"op": "symmetrize", "plane": plane, "direction": "both"}],
            checkpoint=False,
        )
        assert both["ok"] is True, both
        report = both["per_op"][0]["asymmetry"]
        assert report["before"]["unmatched"] == 0, report
        assert report["before"]["max_error_m"] > 0.0002, report
        assert report["before"]["mean_error_m"] > 1e-5, report
        assert report["after"]["max_error_m"] < 1e-6, report
        assert report["after"]["mean_error_m"] < 1e-6, report
        assert report["direction"] == "both"

        copy_before = client.python(
            "import hashlib\n"
            "import numpy as np\n"
            "import blinder\n"
            "obj = blinder.data.objects['SymCopy']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float32)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "left = np.flatnonzero(coords[:, 0] < -0.02)\n"
            "index = int(np.argmax(coords[:, 0]))\n"
            "result = {\n"
            "    'left': int(left.size),\n"
            "    'left_hash': hashlib.sha256(np.ascontiguousarray(coords[left]).tobytes()).hexdigest(),\n"
            "    'index': index,\n"
            "    'position': [float(item) for item in coords[index]],\n"
            "}\n"
        )
        copied = sculpt(
            client,
            object="SymCopy",
            ops=[{"op": "symmetrize", "plane": plane, "direction": "copy_left_to_right"}],
            checkpoint=False,
        )
        assert copied["ok"] is True, copied
        copy_report = copied["per_op"][0]["asymmetry"]
        assert copy_report["before"]["unmatched"] == 0, copy_report
        assert copy_report["before"]["max_error_m"] > 0.0002, copy_report
        assert copy_report["after"]["max_error_m"] < 1e-6, copy_report
        assert copy_report["after"]["mean_error_m"] < 1e-6, copy_report
        copy_after = client.python(
            "import hashlib\n"
            "import numpy as np\n"
            "import blinder\n"
            "obj = blinder.data.objects['SymCopy']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float32)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "left = np.flatnonzero(coords[:, 0] < -0.02)\n"
            f"index = {copy_before['index']}\n"
            f"before = np.array({copy_before['position']!r}, dtype=np.float32)\n"
            "result = {\n"
            "    'left': int(left.size),\n"
            "    'left_hash': hashlib.sha256(np.ascontiguousarray(coords[left]).tobytes()).hexdigest(),\n"
            "    'right_delta': float(np.linalg.norm(coords[index] - before)),\n"
            "}\n"
        )
        assert copy_after["left"] == copy_before["left"] and copy_after["left"] > 10
        assert copy_after["left_hash"] == copy_before["left_hash"]
        assert copy_after["right_delta"] > 0.0001, copy_after

        outside_before = client.python(
            "import hashlib\n"
            "import numpy as np\n"
            "import blinder\n"
            "blinder.create_uv_sphere('OutsideFresh', segments=64, rings=32, radius=0.5, calc_uvs=False)\n"
            "fresh = blinder.data.objects['OutsideFresh']\n"
            "count = len(fresh.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float32)\n"
            "fresh.data.vertices.foreach_get('co', coords.ravel())\n"
            "left = np.array([-0.35, 0.0, 0.0], dtype=np.float32)\n"
            "right = np.array([0.35, 0.0, 0.0], dtype=np.float32)\n"
            "outside = np.flatnonzero(\n"
            "    (np.linalg.norm(coords - left, axis=1) > 0.32)\n"
            "    & (np.linalg.norm(coords - right, axis=1) > 0.32)\n"
            ")\n"
            "mirror = np.flatnonzero(np.linalg.norm(coords - right, axis=1) <= 0.25)\n"
            "result = {\n"
            "    'outside': int(outside.size),\n"
            "    'mirror': int(mirror.size),\n"
            "    'hash': hashlib.sha256(np.ascontiguousarray(coords[outside]).tobytes()).hexdigest(),\n"
            "}\n"
        )
        capped = sculpt(
            client,
            object="Outside",
            symmetry="x",
            ops=[{
                "op": "inflate",
                "amount_m": 0.01,
                "region": {"volume": {"sphere": {"center": [-0.35, 0, 0], "radius": 0.3}}},
            }],
            checkpoint=False,
        )
        assert capped["ok"] is True, capped
        outside_after = client.python(
            "import hashlib\n"
            "import numpy as np\n"
            "import blinder\n"
            "fresh = blinder.data.objects['OutsideFresh']\n"
            "sculpted = blinder.data.objects['Outside']\n"
            "count = len(fresh.data.vertices)\n"
            "base = np.empty((count, 3), dtype=np.float32)\n"
            "now = np.empty((count, 3), dtype=np.float32)\n"
            "fresh.data.vertices.foreach_get('co', base.ravel())\n"
            "sculpted.data.vertices.foreach_get('co', now.ravel())\n"
            "left = np.array([-0.35, 0.0, 0.0], dtype=np.float32)\n"
            "right = np.array([0.35, 0.0, 0.0], dtype=np.float32)\n"
            "outside = np.flatnonzero(\n"
            "    (np.linalg.norm(base - left, axis=1) > 0.32)\n"
            "    & (np.linalg.norm(base - right, axis=1) > 0.32)\n"
            ")\n"
            "mirror = np.flatnonzero(np.linalg.norm(base - right, axis=1) <= 0.25)\n"
            "result = {\n"
            "    'outside': int(outside.size),\n"
            "    'hash': hashlib.sha256(np.ascontiguousarray(now[outside]).tobytes()).hexdigest(),\n"
            "    'mirror_delta': float(np.linalg.norm(now[mirror] - base[mirror], axis=1).max()),\n"
            "}\n"
        )
        assert outside_before["outside"] > 10 and outside_before["mirror"] > 10
        assert outside_after["outside"] == outside_before["outside"]
        assert outside_after["hash"] == outside_before["hash"]
        assert outside_after["mirror_delta"] > 0.005, outside_after

        copy_field_before = digest(client, "CopyField")
        copy_field = sculpt(
            client,
            object="CopyField",
            symmetry={"mirror": {"plane": "x", "mode": "copy_left_to_right"}},
            ops=[{
                "op": "inflate",
                "amount_m": 0.01,
                "region": {"volume": {"half_space": {"point": [0.001, 0, 0], "normal": [-1, 0, 0]}}},
            }],
            checkpoint=False,
        )
        assert copy_field["ok"] is True, copy_field
        assert copy_field["stats"]["displacement"]["verts_moved"] == 0, copy_field["stats"]
        assert digest(client, "CopyField") == copy_field_before

        omit_positive = digest(client, "Omit")
        omitted = sculpt(
            client,
            object="Omit",
            ops=[{
                "op": "inflate",
                "amount_m": 0.01,
                "region": {"volume": {"half_space": {"point": [0, 0, 0], "normal": [1, 0, 0]}}},
            }],
            checkpoint=False,
        )
        assert omitted["ok"] is True and "symmetry" not in omitted["stats"], omitted["stats"]
        omit_after = client.python(
            "import hashlib\n"
            "import numpy as np\n"
            "import blinder\n"
            "blinder.create_uv_sphere('OmitFresh', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "fresh = blinder.data.objects['OmitFresh']\n"
            "sculpted = blinder.data.objects['Omit']\n"
            "count = len(fresh.data.vertices)\n"
            "base = np.empty((count, 3), dtype=np.float32)\n"
            "now = np.empty((count, 3), dtype=np.float32)\n"
            "fresh.data.vertices.foreach_get('co', base.ravel())\n"
            "sculpted.data.vertices.foreach_get('co', now.ravel())\n"
            "positive = np.flatnonzero(base[:, 0] > 1e-6)\n"
            "result = {\n"
            "    'count': int(positive.size),\n"
            "    'hash': hashlib.sha256(np.ascontiguousarray(now[positive]).tobytes()).hexdigest(),\n"
            "    'before': hashlib.sha256(np.ascontiguousarray(base[positive]).tobytes()).hexdigest(),\n"
            "}\n"
        )
        assert omit_after["count"] > 10
        assert omit_after["hash"] == omit_after["before"]
        assert digest(client, "Omit") != omit_positive

        dry_before = digest(client, "Dry")
        dry = sculpt(
            client,
            object="Dry",
            symmetry="x",
            ops=[{
                "op": "inflate",
                "amount_m": 0.01,
                "region": {"volume": {"half_space": {"point": [0, 0, 0], "normal": [1, 0, 0]}}},
            }],
            dry_run=True,
        )
        assert dry["ok"] is True and dry["committed"] is False and dry["checkpoint"] is None, dry
        assert dry["stats"]["displacement"]["max_m"] > 0.005, dry["stats"]
        assert digest(client, "Dry") == dry_before

        bad_before = digest(client, "BadKey")
        bad = sculpt(
            client,
            object="BadKey",
            symmetry={"nope": 1},
            ops=[{"op": "inflate", "amount_m": 0.01}],
            checkpoint=False,
        )
        assert bad["ok"] is False and bad["error"]["code"] == "INVALID_PARAM", bad
        assert "nope" in bad["error"]["message"]
        assert digest(client, "BadKey") == bad_before

        radial_before = digest(client, "Radial")
        radial = sculpt(
            client,
            object="Radial",
            symmetry={"radial": {"axis": [0, 0, 1], "count": 4}},
            ops=[{"op": "inflate", "amount_m": 0.01}],
            checkpoint=False,
        )
        assert radial["ok"] is False and radial["error"]["code"] == "INVALID_PARAM", radial
        assert "radial" in radial["error"]["message"] and "later" in radial["error"]["message"]
        assert "tiled" in radial["error"]["message"] and "combo" in radial["error"]["message"]
        assert digest(client, "Radial") == radial_before

        later_before = digest(client, "LaterOp")
        later = sculpt(
            client,
            object="LaterOp",
            ops=[{"op": "mirror_copy"}, {"op": "break_symmetry"}],
            checkpoint=False,
        )
        assert later["ok"] is False and later["error"]["code"] == "INVALID_PARAM", later
        assert "mirror_copy" in later["error"]["message"] and "later" in later["error"]["message"]
        assert digest(client, "LaterOp") == later_before

        print(
            f"sculpt_symmetry mirror_error_m {measured['symmetry']['max_error_m']:.8f}"
            f" auto_deg {angle:.4f}"
            f" unmatched {unmatched['stats']['symmetry']['unmatched']}"
            f" symmetrize_before_m {report['before']['max_error_m']:.6f}"
            f" symmetrize_after_m {report['after']['max_error_m']:.8f}"
        )
    finally:
        client.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: sculpt_symmetry_test.py <blinder>")
    run(sys.argv[1])
