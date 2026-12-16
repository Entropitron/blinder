#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for sculpt procedural detail ops.

The noise grid is 24 by 24 segments (625 vertices). ``noise_displace`` splits
``|z| / amplitude_m`` into four equal bins of [0, 1], each within 0.02 of
0.25. A second identical call writes the same float32 positions. ``wear``
moves a raised cap and leaves a concave dent. ``pattern`` stripes hit one
peak and one zero. ``scatter_stamp`` places 3 peaks and does not change the
edge hash. Unknown ops and keys are INVALID_PARAM.

Takes the blinder binary as argv. run_suite.py passes it. This file is not
pure Python.
"""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any


NOISE_SEGMENTS = 24
NOISE_AMPLITUDE_M = 0.01
NOISE_WAVELENGTH_M = 0.011
WEAR_DEPTH_M = 0.005
STAMP_COUNT = 3
STAMP_RADIUS_M = 0.09
STAMP_AMOUNT_M = 0.01
PATTERN_AMPLITUDE_M = 0.01
PATTERN_WAVELENGTH_M = 1.0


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
    arguments.setdefault("device", "cpu")
    arguments.setdefault("checkpoint", False)
    return client.tool("blinder_sculpt", arguments)


def digest(client: McpClient, name: str) -> str:
    return client.python(
        "import hashlib\n"
        "import numpy as np\n"
        "import blinder\n"
        f"obj = blinder.data.objects[{name!r}]\n"
        "count = len(obj.data.vertices)\n"
        "coords = np.empty(count * 3, dtype=np.float32)\n"
        "obj.data.vertices.foreach_get('co', coords)\n"
        "result = hashlib.sha256(np.ascontiguousarray(coords).tobytes()).hexdigest()\n"
    )


def _sheet(name: str) -> str:
    return (
        "n = 5\n"
        "xs = [index / 4 for index in range(n)]\n"
        "verts = [(x, y, 0.0) for y in xs for x in xs]\n"
        "faces = []\n"
        "def idx(x, y):\n"
        "    return x + y * n\n"
        "for y in range(n - 1):\n"
        "    for x in range(n - 1):\n"
        "        faces.append((idx(x, y), idx(x + 1, y), idx(x + 1, y + 1), idx(x, y + 1)))\n"
        f"blinder.create_mesh({name!r}, verts, faces)\n"
    )


def _distance(a: list[float], b: list[float]) -> float:
    return sum((float(a[i]) - float(b[i])) ** 2 for i in range(3)) ** 0.5


def _near(got: list[float], expect: list[float], tol: float) -> bool:
    return all(abs(float(a) - float(b)) <= tol for a, b in zip(got, expect))


def run(binary: str) -> None:
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = client.call("tools/list")["result"]["tools"]
        sculpt_tool = next(item for item in tools if item["name"] == "blinder_sculpt")
        text = sculpt_tool["description"]
        for phrase in ("noise_displace", "scatter_stamp", "wear", "pattern"):
            assert phrase in text, phrase

        client.python(
            "import blinder\n"
            "blinder.clear_scene()\n"
            "blinder.create_grid('Plain', x_segments=4, y_segments=4, size=1.0, calc_uvs=False)\n"
            "for name in ('Noise', 'NoiseB', 'NoiseRef'):\n"
            f"    blinder.create_grid(name, x_segments={NOISE_SEGMENTS}, y_segments={NOISE_SEGMENTS}, size=1.0, calc_uvs=False)\n"
            "blinder.create_grid('Stamp', x_segments=16, y_segments=16, size=1.0, calc_uvs=False)\n"
            + _sheet("Stripes")
            + _sheet("Checker")
            + "result = True\n"
        )

        before = digest(client, "Plain")
        unknown = sculpt(client, object="Plain", ops=[{"op": "not_an_op"}])
        assert unknown["ok"] is False and unknown["error"]["code"] == "INVALID_PARAM", unknown
        assert "noise_displace" in unknown["error"]["message"], unknown
        valid_ops = unknown["error"]["details"]["valid_ops"]
        for name in ("noise_displace", "scatter_stamp", "wear", "pattern"):
            assert name in valid_ops, unknown
        assert digest(client, "Plain") == before

        bad_key = sculpt(
            client,
            object="Plain",
            ops=[{
                "op": "noise_displace",
                "amplitude_m": NOISE_AMPLITUDE_M,
                "wavelength_m": NOISE_WAVELENGTH_M,
                "nope": 1,
            }],
        )
        assert bad_key["ok"] is False and bad_key["error"]["code"] == "INVALID_PARAM", bad_key
        assert "amplitude_m" in bad_key["error"]["message"], bad_key
        assert "amplitude_m" in bad_key["error"]["details"]["valid_keys"], bad_key
        assert bad_key["error"]["path"] == "ops[0].nope", bad_key
        assert digest(client, "Plain") == before

        noise_op = {
            "op": "noise_displace",
            "amplitude_m": NOISE_AMPLITUDE_M,
            "wavelength_m": NOISE_WAVELENGTH_M,
            "seed": 0,
        }
        first = sculpt(client, object="Noise", ops=[noise_op])
        second = sculpt(client, object="NoiseB", ops=[noise_op])
        assert first["ok"] is True and first["committed"] is True, first
        assert first["device"]["used"] == "cpu", first
        assert second["ok"] is True and second["committed"] is True, second
        report = client.python(
            "import hashlib\n"
            "import numpy as np\n"
            "import blinder\n"
            "def coords(name):\n"
            "    mesh = blinder.data.objects[name].data\n"
            "    raw = np.empty(len(mesh.vertices) * 3, dtype=np.float32)\n"
            "    mesh.vertices.foreach_get('co', raw)\n"
            "    return np.ascontiguousarray(raw).reshape(-1, 3)\n"
            "now = coords('Noise')\n"
            "copy = coords('NoiseB')\n"
            "ref = coords('NoiseRef')\n"
            "amp = 0.01\n"
            "delta_z = now[:, 2] - ref[:, 2]\n"
            "ratio = np.minimum(np.abs(delta_z) / amp, 1.0)\n"
            "counts, _ = np.histogram(ratio, bins=[0.0, 0.25, 0.5, 0.75, 1.0])\n"
            "mesh = blinder.data.objects['Noise'].data\n"
            "pairs = np.empty(len(mesh.edges) * 2, dtype=np.int32)\n"
            "mesh.edges.foreach_get('vertices', pairs)\n"
            "pairs = pairs.reshape(-1, 2)\n"
            "same = np.abs(now[pairs[:, 0], 2] - now[pairs[:, 1], 2]) <= 1e-8\n"
            "result = {\n"
            "    'count': int(now.shape[0]),\n"
            "    'equal': bool(np.array_equal(now, copy)),\n"
            "    'hash': hashlib.sha256(now.tobytes()).hexdigest(),\n"
            "    'hash_b': hashlib.sha256(copy.tobytes()).hexdigest(),\n"
            "    'shares': [float(share) for share in (counts / counts.sum())],\n"
            "    'outside': int(np.count_nonzero((np.abs(delta_z) / amp) > 1.0 + 1e-5)),\n"
            "    'max_xy': float(np.max(np.abs(now[:, :2] - ref[:, :2]))),\n"
            "    'same_neighbor_fraction': float(np.mean(same)),\n"
            "}\n"
        )
        assert report["count"] == (NOISE_SEGMENTS + 1) ** 2, report
        assert report["equal"] is True and report["hash"] == report["hash_b"], report
        assert report["outside"] == 0, report
        assert report["max_xy"] <= 1e-6, report
        assert report["same_neighbor_fraction"] <= 0.05, report
        for share in report["shares"]:
            assert abs(share - 0.25) <= 0.02, report

        wear = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "from blinder.sculpt.detail import CONVEX_DOT_EPS\n"
            "from blinder.sculpt.mesh import from_object, umbrella_once\n"
            "from blinder.sculpt.ops import vertex_normals\n"
            "obj = blinder.create_grid('Wear', x_segments=16, y_segments=16, size=1.0, calc_uvs=False)\n"
            "mesh_id = obj.data\n"
            "count = len(mesh_id.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float64)\n"
            "mesh_id.vertices.foreach_get('co', coords.ravel())\n"
            "cap = int(np.argmin(coords[:, 0] ** 2 + coords[:, 1] ** 2))\n"
            "dent = int(np.argmin((coords[:, 0] + 0.35) ** 2 + (coords[:, 1] - 0.35) ** 2))\n"
            "coords[cap, 2] = 0.03\n"
            "coords[dent, 2] = -0.03\n"
            "mesh_id.vertices.foreach_set('co', np.ascontiguousarray(coords, dtype=np.float32).ravel())\n"
            "mesh_id.update()\n"
            "arrays = from_object(obj)\n"
            "normals = vertex_normals(arrays.positions, arrays.triangles)\n"
            "mean = umbrella_once(arrays.positions, arrays.offsets, arrays.neighbors)\n"
            "dots = np.einsum('ij,ij->i', arrays.positions - mean, normals)\n"
            "convex = dots > CONVEX_DOT_EPS\n"
            "flat = next(index for index in range(count) if (not convex[index]) and index != dent and index != cap)\n"
            "stored = np.empty((count, 3), dtype=np.float64)\n"
            "mesh_id.vertices.foreach_get('co', stored.ravel())\n"
            "result = {\n"
            "    'cap': cap,\n"
            "    'dent': dent,\n"
            "    'flat': int(flat),\n"
            "    'convex': [bool(flag) for flag in convex.tolist()],\n"
            "    'positions': stored.tolist(),\n"
            "    'normals': normals.tolist(),\n"
            "    'cap_dot': float(dots[cap]),\n"
            "    'dent_dot': float(dots[dent]),\n"
            "}\n"
        )
        assert wear["convex"][wear["cap"]] is True, wear["cap_dot"]
        assert wear["convex"][wear["dent"]] is False, wear["dent_dot"]
        assert wear["convex"][wear["flat"]] is False, wear["flat"]
        assert wear["cap_dot"] > 1e-4, wear["cap_dot"]
        assert wear["dent_dot"] < -1e-4, wear["dent_dot"]
        worn = sculpt(client, object="Wear", ops=[{"op": "wear", "depth_m": WEAR_DEPTH_M}])
        assert worn["ok"] is True and worn["committed"] is True, worn
        assert worn["device"]["used"] == "cpu", worn
        after = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "mesh = blinder.data.objects['Wear'].data\n"
            "coords = np.empty((len(mesh.vertices), 3), dtype=np.float64)\n"
            "mesh.vertices.foreach_get('co', coords.ravel())\n"
            "result = coords.tolist()\n"
        )
        moved_convex = 0
        for index, (start, end) in enumerate(zip(wear["positions"], after)):
            distance = _distance(start, end)
            was_convex = wear["convex"][index]
            if was_convex:
                assert distance > 1e-6, (index, distance)
                assert distance <= WEAR_DEPTH_M + 1e-8, (index, distance)
                moved_convex += 1
            else:
                assert distance <= 1e-9, (index, distance)
        assert moved_convex >= 1, moved_convex
        cap_delta = [after[wear["cap"]][axis] - wear["positions"][wear["cap"]][axis] for axis in range(3)]
        inward = sum(cap_delta[axis] * wear["normals"][wear["cap"]][axis] for axis in range(3))
        assert inward < 0.0, (cap_delta, inward)
        assert _distance(after[wear["dent"]], wear["positions"][wear["dent"]]) <= 1e-9
        assert _distance(after[wear["flat"]], wear["positions"][wear["flat"]]) <= 1e-9

        stripes_before = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "from blinder.sculpt.mesh import from_object\n"
            "from blinder.sculpt.ops import vertex_normals\n"
            "def sample(name):\n"
            "    obj = blinder.data.objects[name]\n"
            "    count = len(obj.data.vertices)\n"
            "    coords = np.empty((count, 3), dtype=np.float64)\n"
            "    obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "    normals = vertex_normals(from_object(obj).positions, from_object(obj).triangles)\n"
            "    def find(x, y):\n"
            "        return int(np.argmin(np.abs(coords[:, 0] - x) + np.abs(coords[:, 1] - y)))\n"
            "    peak = find(0.25, 0.0)\n"
            "    zero = find(0.0, 0.0)\n"
            "    return {\n"
            "        'peak': peak,\n"
            "        'zero': zero,\n"
            "        'peak_co': coords[peak].tolist(),\n"
            "        'zero_co': coords[zero].tolist(),\n"
            "        'peak_n': normals[peak].tolist(),\n"
            "        'zero_n': normals[zero].tolist(),\n"
            "    }\n"
            "result = sample('Stripes')\n"
        )
        striped = sculpt(
            client,
            object="Stripes",
            ops=[{
                "op": "pattern",
                "kind": "stripes",
                "amplitude_m": PATTERN_AMPLITUDE_M,
                "wavelength_m": PATTERN_WAVELENGTH_M,
                "axis": "x",
            }],
        )
        assert striped["ok"] is True and striped["committed"] is True, striped
        stripes_after = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "mesh = blinder.data.objects['Stripes'].data\n"
            "coords = np.empty((len(mesh.vertices), 3), dtype=np.float64)\n"
            "mesh.vertices.foreach_get('co', coords.ravel())\n"
            "result = coords.tolist()\n"
        )
        peak = stripes_before["peak"]
        zero = stripes_before["zero"]
        expect_peak = [PATTERN_AMPLITUDE_M * component for component in stripes_before["peak_n"]]
        got_peak = [stripes_after[peak][axis] - stripes_before["peak_co"][axis] for axis in range(3)]
        got_zero = [stripes_after[zero][axis] - stripes_before["zero_co"][axis] for axis in range(3)]
        assert _near(got_peak, expect_peak, 1e-6), (got_peak, expect_peak)
        assert _near(got_zero, [0.0, 0.0, 0.0], 1e-6), got_zero

        checker_before = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "from blinder.sculpt.mesh import from_object\n"
            "from blinder.sculpt.ops import vertex_normals\n"
            "obj = blinder.data.objects['Checker']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float64)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "normals = vertex_normals(from_object(obj).positions, from_object(obj).triangles)\n"
            "def find(x, y):\n"
            "    return int(np.argmin(np.abs(coords[:, 0] - x) + np.abs(coords[:, 1] - y)))\n"
            "positive = find(0.25, 0.25)\n"
            "negative = find(0.25, 0.75)\n"
            "zero = find(0.0, 0.25)\n"
            "result = {\n"
            "    'positive': positive,\n"
            "    'negative': negative,\n"
            "    'zero': zero,\n"
            "    'positive_co': coords[positive].tolist(),\n"
            "    'negative_co': coords[negative].tolist(),\n"
            "    'zero_co': coords[zero].tolist(),\n"
            "    'positive_n': normals[positive].tolist(),\n"
            "    'negative_n': normals[negative].tolist(),\n"
            "}\n"
        )
        checked = sculpt(
            client,
            object="Checker",
            ops=[{
                "op": "pattern",
                "kind": "checker",
                "amplitude_m": PATTERN_AMPLITUDE_M,
                "wavelength_m": PATTERN_WAVELENGTH_M,
                "axis": "x",
            }],
        )
        assert checked["ok"] is True, checked
        checker_after = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "mesh = blinder.data.objects['Checker'].data\n"
            "coords = np.empty((len(mesh.vertices), 3), dtype=np.float64)\n"
            "mesh.vertices.foreach_get('co', coords.ravel())\n"
            "result = coords.tolist()\n"
        )
        positive = checker_before["positive"]
        negative = checker_before["negative"]
        checker_zero = checker_before["zero"]
        got_positive = [checker_after[positive][axis] - checker_before["positive_co"][axis] for axis in range(3)]
        got_negative = [checker_after[negative][axis] - checker_before["negative_co"][axis] for axis in range(3)]
        got_checker_zero = [checker_after[checker_zero][axis] - checker_before["zero_co"][axis] for axis in range(3)]
        expect_positive = [PATTERN_AMPLITUDE_M * component for component in checker_before["positive_n"]]
        expect_negative = [-PATTERN_AMPLITUDE_M * component for component in checker_before["negative_n"]]
        assert _near(got_positive, expect_positive, 1e-6), (got_positive, expect_positive)
        assert _near(got_negative, expect_negative, 1e-6), (got_negative, expect_negative)
        assert _near(got_checker_zero, [0.0, 0.0, 0.0], 1e-6), got_checker_zero

        edges_before = client.python(
            "import blinder\n"
            "from blinder.sculpt.transfer import connectivity_token\n"
            "result = connectivity_token(blinder.data.objects['Stamp'].data).hex()\n"
        )
        stamped = sculpt(
            client,
            object="Stamp",
            ops=[{
                "op": "scatter_stamp",
                "count": STAMP_COUNT,
                "radius_m": STAMP_RADIUS_M,
                "amount_m": STAMP_AMOUNT_M,
                "seed": 0,
            }],
        )
        assert stamped["ok"] is True and stamped["committed"] is True, stamped
        assert stamped["device"]["used"] == "cpu", stamped
        stamp_report = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "from blinder.sculpt.transfer import connectivity_token\n"
            "obj = blinder.data.objects['Stamp']\n"
            "mesh = obj.data\n"
            "count = len(mesh.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float64)\n"
            "mesh.vertices.foreach_get('co', coords.ravel())\n"
            "pairs = np.empty(len(mesh.edges) * 2, dtype=np.int32)\n"
            "mesh.edges.foreach_get('vertices', pairs)\n"
            "pairs = pairs.reshape(-1, 2)\n"
            "result = {\n"
            "    'z': coords[:, 2].tolist(),\n"
            "    'edges': pairs.tolist(),\n"
            "    'connectivity': connectivity_token(mesh).hex(),\n"
            "}\n"
        )
        assert stamp_report["connectivity"] == edges_before, stamp_report["connectivity"]
        heights = stamp_report["z"]
        peaks = [index for index, height in enumerate(heights) if abs(height - STAMP_AMOUNT_M) <= 1e-6]
        still = [index for index, height in enumerate(heights) if abs(height) <= 1e-9]
        assert len(peaks) == STAMP_COUNT, peaks
        assert len(still) > 0, len(still)
        neighbors: dict[int, list[int]] = {index: [] for index in peaks}
        for a, b in stamp_report["edges"]:
            if a in neighbors:
                neighbors[a].append(b)
            if b in neighbors:
                neighbors[b].append(a)
        for peak in peaks:
            assert neighbors[peak], peak
            assert all(heights[peak] > heights[other] + 1e-6 for other in neighbors[peak]), peak

        print(
            f"[PASS] sculpt detail noise_bins {['%.3f' % share for share in report['shares']]}"
            f" wear_convex {moved_convex} stamp_peaks {len(peaks)}"
        )
    finally:
        client.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: sculpt_detail_test.py <blinder>")
    run(sys.argv[1])
