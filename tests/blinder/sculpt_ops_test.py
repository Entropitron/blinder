#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for the remaining blinder_sculpt shape ops.

One analytic check per op:

- draw: on a flat grid, amount_m 0.01 and the default vertex normal move interior z by 0.01.
- offset: a unit +X vector and amount_m 0.02 moves x by 0.02 and leaves y and z.
- grab rigid: delta translates the region and keeps relative positions.
  grab elastic: from/to is the delta to - from; the centre moves by the full delta
  and a vertex outside the falloff stays put.
- scale_region: a planar rectangle scaled by 2 on its long principal axis doubles
  that extent and keeps the short axis.
- rotate: 90 degrees about +Z moves a point on +X to +Y.
- twist: 90 degrees about +Z puts the far end of a +Z line onto +Y relative to
  the pivot and leaves the pivot end unrotated.
- bend: 180 degrees about +Y turns a centered +X segment of length 2 into a
  semicircle in the XZ plane. Radius is length/pi, bulging toward -Z.
- flatten: amount 1 with plane fit puts every vertex on the least-squares plane.
- fill: level surround raises one pushed-down vertex back to the surrounding
  plane and does not raise a vertex that is already above its neighbours.
- scrape: lowers one pushed-up vertex back to that plane and leaves a vertex
  that is already below its neighbours.
- relax: mode tangential removes a spike's lateral offset and keeps its z.
- blob: roundness 0 matches inflate along the smoothed normal. roundness 1
  moves each vertex onto the sphere centered at the centroid whose radius is
  the region's maximum distance from that centroid.

An unknown key is INVALID_PARAM, lists the valid keys, and leaves positions bit-equal.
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
        "coords = np.empty((count, 3), dtype=np.float32)\n"
        "obj.data.vertices.foreach_get('co', coords.ravel())\n"
        "result = hashlib.sha256(np.ascontiguousarray(coords).tobytes()).hexdigest()\n"
    )


def coords(client: McpClient, name: str) -> list[list[float]]:
    return client.python(
        "import numpy as np\n"
        "import blinder\n"
        f"obj = blinder.data.objects[{name!r}]\n"
        "count = len(obj.data.vertices)\n"
        "raw = np.empty((count, 3), dtype=np.float32)\n"
        "obj.data.vertices.foreach_get('co', raw.ravel())\n"
        "result = raw.astype(np.float64).tolist()\n"
    )


def _near(got: list[float], expect: list[float], tol: float = 1e-5) -> bool:
    return all(abs(float(a) - float(b)) <= tol for a, b in zip(got, expect))


def run(binary: str) -> None:
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = client.call("tools/list")["result"]["tools"]
        sculpt_tool = next(item for item in tools if item["name"] == "blinder_sculpt")
        text = sculpt_tool["description"]
        for phrase in (
            "draw",
            "offset",
            "grab",
            "scale_region",
            "rotate",
            "twist",
            "bend",
            "flatten",
            "fill",
            "scrape",
            "relax",
            "blob",
            "amount_m",
            "region_pca",
            "roundness",
        ):
            assert phrase in text, phrase

        client.python(
            "import blinder\n"
            "blinder.clear_scene()\n"
            "blinder.create_grid('Plain', x_segments=4, y_segments=4, size=2.0, calc_uvs=False)\n"
            "blinder.create_grid('Draw', x_segments=8, y_segments=8, size=2.0, calc_uvs=False)\n"
            "blinder.create_grid('DrawRef', x_segments=8, y_segments=8, size=2.0, calc_uvs=False)\n"
            "blinder.create_grid('Fill', x_segments=8, y_segments=8, size=2.0, calc_uvs=False)\n"
            "blinder.create_grid('Scrape', x_segments=8, y_segments=8, size=2.0, calc_uvs=False)\n"
            "blinder.create_grid('Relax', x_segments=8, y_segments=8, size=2.0, calc_uvs=False)\n"
            "blinder.create_mesh('Offset', [(0.1, 0.2, 0.3), (-0.4, 0.5, -0.2), (0.0, 0.0, 0.7)], [(0, 1, 2)])\n"
            "blinder.create_mesh('GrabRigid', [(0.0, 0.0, 0.0), (0.25, 0.0, 0.0), (2.0, 0.5, 0.0)], [], edges=[(0, 1), (1, 2)])\n"
            "blinder.create_mesh('GrabElastic', [(0.0, 0.0, 0.0), (1.5, 0.0, 0.0)], [], edges=[(0, 1)])\n"
            "blinder.create_mesh('Rect', [(-2.0, -0.5, 0.0), (2.0, -0.5, 0.0), (2.0, 0.5, 0.0), (-2.0, 0.5, 0.0)], [(0, 1, 2, 3)])\n"
            "blinder.create_mesh('Turn', [(1.0, 0.0, 0.0), (1.2, 0.15, 0.0), (0.85, 0.2, 0.0)], [(0, 1, 2)])\n"
            "blinder.create_mesh('Twist', [(1.0, 0.0, 0.0), (1.0, 0.0, 0.5), (1.0, 0.0, 1.0)], [], edges=[(0, 1), (1, 2)])\n"
            "blinder.create_mesh('Bend', [(-1.0, 0.0, 0.0), (-0.5, 0.0, 0.0), (0.0, 0.0, 0.0), (0.5, 0.0, 0.0), (1.0, 0.0, 0.0)], [], edges=[(0, 1), (1, 2), (2, 3), (3, 4)])\n"
            "blinder.create_mesh('Flat', [(0.0, 0.0, 0.0), (1.0, 0.0, 0.2), (0.0, 1.0, -0.15), (1.0, 1.0, 0.35)], [], edges=[(0, 1), (1, 2), (2, 3)])\n"
            "blinder.create_mesh('Blob', [(2.0, 0.0, 0.0), (0.0, 1.0, 0.0), (-2.0, 0.0, 0.0), (0.0, -1.0, 0.0)], [(0, 1, 2, 3)])\n"
            "blinder.create_uv_sphere('Inflate', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('BlobRound', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "result = True\n"
        )

        before = digest(client, "Plain")
        unknown = sculpt(
            client,
            object="Plain",
            ops=[{"op": "draw", "amount_m": 0.01, "nope": 1}],
        )
        assert unknown["ok"] is False and unknown["error"]["code"] == "INVALID_PARAM", unknown
        assert "nope" in unknown["error"]["message"], unknown
        assert unknown["error"]["path"] == "ops[0].nope", unknown
        valid = unknown["error"]["details"]["valid_keys"]
        for key in ("op", "amount_m", "dir", "region", "strength", "label"):
            assert key in valid, unknown
        assert digest(client, "Plain") == before

        drawn = sculpt(client, object="Draw", ops=[{"op": "draw", "amount_m": 0.01}])
        assert drawn["ok"] is True and drawn["committed"] is True, drawn
        draw_report = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "now_obj = blinder.data.objects['Draw']\n"
            "ref_obj = blinder.data.objects['DrawRef']\n"
            "count = len(now_obj.data.vertices)\n"
            "now = np.empty((count, 3), dtype=np.float32)\n"
            "ref = np.empty((count, 3), dtype=np.float32)\n"
            "now_obj.data.vertices.foreach_get('co', now.ravel())\n"
            "ref_obj.data.vertices.foreach_get('co', ref.ravel())\n"
            "now = now.astype(np.float64)\n"
            "ref = ref.astype(np.float64)\n"
            "interior = (np.abs(ref[:, 0]) < 0.999) & (np.abs(ref[:, 1]) < 0.999)\n"
            "result = {\n"
            "    'count': int(interior.sum()),\n"
            "    'max_abs_z': float(np.max(np.abs(now[interior, 2] - 0.01))),\n"
            "    'max_abs_xy': float(np.max(np.abs(now[interior, :2] - ref[interior, :2]))),\n"
            "}\n"
        )
        assert draw_report["count"] > 10, draw_report
        assert draw_report["max_abs_z"] <= 1e-5, draw_report
        assert draw_report["max_abs_xy"] <= 1e-5, draw_report

        shifted = sculpt(
            client,
            object="Offset",
            ops=[{"op": "offset", "vector": [1, 0, 0], "amount_m": 0.02}],
        )
        assert shifted["ok"] is True, shifted
        offset_rows = coords(client, "Offset")
        originals = [(0.1, 0.2, 0.3), (-0.4, 0.5, -0.2), (0.0, 0.0, 0.7)]
        for before_row, after_row in zip(originals, offset_rows):
            assert abs(after_row[0] - before_row[0] - 0.02) <= 1e-6, (before_row, after_row)
            assert abs(after_row[1] - before_row[1]) <= 1e-6, (before_row, after_row)
            assert abs(after_row[2] - before_row[2]) <= 1e-6, (before_row, after_row)

        rigid = sculpt(
            client,
            object="GrabRigid",
            ops=[{
                "op": "grab",
                "mode": "rigid",
                "delta": [0.25, -0.125, 0.0625],
                "region": {"volume": {"box": {"center": [0.125, 0, 0], "size": [1, 1, 1]}}},
            }],
        )
        assert rigid["ok"] is True, rigid
        rigid_rows = coords(client, "GrabRigid")
        assert _near(rigid_rows[0], [0.25, -0.125, 0.0625]), rigid_rows
        assert _near(rigid_rows[1], [0.5, -0.125, 0.0625]), rigid_rows
        assert _near(rigid_rows[2], [2.0, 0.5, 0.0]), rigid_rows
        moved = [rigid_rows[1][axis] - rigid_rows[0][axis] for axis in range(3)]
        assert _near(moved, [0.25, 0.0, 0.0]), rigid_rows

        elastic = sculpt(
            client,
            object="GrabElastic",
            ops=[{
                "op": "grab",
                "mode": "elastic",
                "from": [0, 0, 0],
                "to": [0, 0.25, 0],
                "region": {
                    "volume": {"sphere": {"center": [0, 0, 0], "radius": 0.5}},
                    "falloff": {"curve": "linear", "hardness": 0},
                },
            }],
        )
        assert elastic["ok"] is True, elastic
        elastic_rows = coords(client, "GrabElastic")
        assert _near(elastic_rows[0], [0.0, 0.25, 0.0]), elastic_rows
        assert _near(elastic_rows[1], [1.5, 0.0, 0.0]), elastic_rows

        scaled = sculpt(
            client,
            object="Rect",
            ops=[{
                "op": "scale_region",
                "pivot": "centroid",
                "scale": [2, 1, 1],
                "frame": "region_pca",
            }],
        )
        assert scaled["ok"] is True, scaled
        rect = coords(client, "Rect")
        xs = [row[0] for row in rect]
        ys = [row[1] for row in rect]
        zs = [row[2] for row in rect]
        assert abs((max(xs) - min(xs)) - 8.0) <= 1e-5, rect
        assert abs((max(ys) - min(ys)) - 1.0) <= 1e-5, rect
        assert max(abs(item) for item in zs) <= 1e-5, rect

        turned = sculpt(
            client,
            object="Turn",
            ops=[{"op": "rotate", "angle_deg": 90, "axis": [0, 0, 1], "pivot": [0, 0, 0]}],
        )
        assert turned["ok"] is True, turned
        turn = coords(client, "Turn")
        assert _near(turn[0], [0.0, 1.0, 0.0]), turn

        twisted = sculpt(
            client,
            object="Twist",
            ops=[{"op": "twist", "angle_deg": 90, "axis": [0, 0, 1], "pivot": [0, 0, 0]}],
        )
        assert twisted["ok"] is True, twisted
        twist = coords(client, "Twist")
        assert _near(twist[0], [1.0, 0.0, 0.0]), twist
        assert _near(twist[2], [0.0, 1.0, 1.0]), twist

        bent = sculpt(
            client,
            object="Bend",
            ops=[{"op": "bend", "angle_deg": 180, "axis": [0, 1, 0], "pivot": [0, 0, 0]}],
        )
        assert bent["ok"] is True, bent
        radius = 2.0 / math.pi
        bend = coords(client, "Bend")
        assert _near(bend[0], [-radius, 0.0, -radius]), bend
        assert _near(bend[2], [0.0, 0.0, 0.0]), bend
        assert _near(bend[4], [radius, 0.0, -radius]), bend
        assert max(abs(row[1]) for row in bend) <= 1e-5, bend

        flat = sculpt(
            client,
            object="Flat",
            ops=[{"op": "flatten", "plane": "fit", "amount": 1}],
        )
        assert flat["ok"] is True, flat
        flat_report = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "original = np.array([\n"
            "    [0.0, 0.0, 0.0],\n"
            "    [1.0, 0.0, 0.2],\n"
            "    [0.0, 1.0, -0.15],\n"
            "    [1.0, 1.0, 0.35],\n"
            "], dtype=np.float64)\n"
            "obj = blinder.data.objects['Flat']\n"
            "count = len(obj.data.vertices)\n"
            "now = np.empty((count, 3), dtype=np.float32)\n"
            "obj.data.vertices.foreach_get('co', now.ravel())\n"
            "now = now.astype(np.float64)\n"
            "center = original.mean(axis=0)\n"
            "_u, _s, vt = np.linalg.svd(original - center, full_matrices=False)\n"
            "normal = vt[-1]\n"
            "signed = (original - center) @ normal\n"
            "expected = original - signed[:, None] * normal\n"
            "residual = (now - center) @ normal\n"
            "result = {\n"
            "    'max_abs': float(np.max(np.abs(now - expected))),\n"
            "    'plane': float(np.max(np.abs(residual))),\n"
            "}\n"
        )
        assert flat_report["max_abs"] <= 1e-5, flat_report
        assert flat_report["plane"] <= 1e-5, flat_report

        fill_setup = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "obj = blinder.data.objects['Fill']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float64)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "center = int(np.argmin(coords[:, 0] ** 2 + coords[:, 1] ** 2))\n"
            "origin = coords[center, :2].copy()\n"
            "dist = np.linalg.norm(coords[:, :2] - origin, axis=1)\n"
            "far = np.flatnonzero((dist > 0.6) & (np.abs(coords[:, 0]) < 0.9) & (np.abs(coords[:, 1]) < 0.9))\n"
            "other = int(far[0])\n"
            "coords[center, 2] = -0.02\n"
            "coords[other, 2] = 0.04\n"
            "obj.data.vertices.foreach_set('co', np.ascontiguousarray(coords, dtype=np.float32).ravel())\n"
            "obj.data.update()\n"
            "result = {'center': center, 'other': other, 'origin_xy': origin.astype(np.float64).tolist()}\n"
        )
        filled = sculpt(client, object="Fill", ops=[{"op": "fill", "level": "surround"}])
        assert filled["ok"] is True, filled
        fill_rows = coords(client, "Fill")
        dent = fill_rows[fill_setup["center"]]
        raised = fill_rows[fill_setup["other"]]
        assert abs(dent[2]) <= 1e-5, (dent, fill_setup)
        assert abs(dent[0] - fill_setup["origin_xy"][0]) <= 1e-5, dent
        assert abs(dent[1] - fill_setup["origin_xy"][1]) <= 1e-5, dent
        assert abs(raised[2] - 0.04) <= 1e-5, raised

        scrape_setup = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "obj = blinder.data.objects['Scrape']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float64)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "center = int(np.argmin(coords[:, 0] ** 2 + coords[:, 1] ** 2))\n"
            "origin = coords[center, :2].copy()\n"
            "dist = np.linalg.norm(coords[:, :2] - origin, axis=1)\n"
            "far = np.flatnonzero((dist > 0.6) & (np.abs(coords[:, 0]) < 0.9) & (np.abs(coords[:, 1]) < 0.9))\n"
            "other = int(far[0])\n"
            "coords[center, 2] = 0.02\n"
            "coords[other, 2] = -0.04\n"
            "obj.data.vertices.foreach_set('co', np.ascontiguousarray(coords, dtype=np.float32).ravel())\n"
            "obj.data.update()\n"
            "result = {'center': center, 'other': other}\n"
        )
        scraped = sculpt(client, object="Scrape", ops=[{"op": "scrape"}])
        assert scraped["ok"] is True, scraped
        scrape_rows = coords(client, "Scrape")
        peak = scrape_rows[scrape_setup["center"]]
        sunk = scrape_rows[scrape_setup["other"]]
        assert abs(peak[2]) <= 1e-5, peak
        assert abs(sunk[2] + 0.04) <= 1e-5, sunk

        relax_setup = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "obj = blinder.data.objects['Relax']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float64)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "center = int(np.argmin(coords[:, 0] ** 2 + coords[:, 1] ** 2))\n"
            "origin = coords[center].copy()\n"
            "coords[center] = origin + np.array([0.05, -0.02, 0.03])\n"
            "obj.data.vertices.foreach_set('co', np.ascontiguousarray(coords, dtype=np.float32).ravel())\n"
            "obj.data.update()\n"
            "result = {'center': center, 'origin': origin.tolist(), 'z': float(origin[2] + 0.03)}\n"
        )
        relaxed = sculpt(client, object="Relax", ops=[{"op": "relax", "mode": "tangential"}])
        assert relaxed["ok"] is True, relaxed
        spike = coords(client, "Relax")[relax_setup["center"]]
        assert abs(spike[0] - relax_setup["origin"][0]) <= 1e-5, spike
        assert abs(spike[1] - relax_setup["origin"][1]) <= 1e-5, spike
        assert abs(spike[2] - relax_setup["z"]) <= 1e-5, spike

        grown = sculpt(client, object="Inflate", ops=[{"op": "inflate", "amount_m": 0.01}])
        assert grown["ok"] is True, grown
        rounded = sculpt(
            client,
            object="BlobRound",
            ops=[{"op": "blob", "amount_m": 0.01, "roundness": 0}],
        )
        assert rounded["ok"] is True, rounded
        match = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "def read(name):\n"
            "    obj = blinder.data.objects[name]\n"
            "    count = len(obj.data.vertices)\n"
            "    raw = np.empty((count, 3), dtype=np.float32)\n"
            "    obj.data.vertices.foreach_get('co', raw.ravel())\n"
            "    return raw.astype(np.float64)\n"
            "delta = read('BlobRound') - read('Inflate')\n"
            "result = {'max_abs': float(np.max(np.abs(delta)))}\n"
        )
        assert match["max_abs"] <= 1e-6, match

        blobbed = sculpt(
            client,
            object="Blob",
            ops=[{"op": "blob", "amount_m": 0.01, "roundness": 1}],
        )
        assert blobbed["ok"] is True, blobbed
        blob = coords(client, "Blob")
        # Sphere: centroid of the quad is the origin, radius is the max
        # distance 2. roundness 1 keeps each ray and lands on that sphere.
        expect = [[2.0, 0.0, 0.0], [0.0, 2.0, 0.0], [-2.0, 0.0, 0.0], [0.0, -2.0, 0.0]]
        for got, wanted in zip(blob, expect):
            assert _near(got, wanted), blob
        for row in blob:
            distance = math.sqrt(sum(component * component for component in row))
            assert abs(distance - 2.0) <= 1e-5, blob

        print(
            f"sculpt_ops draw_z {draw_report['max_abs_z']:.8f}"
            f" bend_r {radius:.6f}"
            f" blob_match {match['max_abs']:.8f}"
            f" flat {flat_report['max_abs']:.8f}"
        )
    finally:
        client.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: sculpt_ops_test.py <blinder>")
    run(sys.argv[1])
