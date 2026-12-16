#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for blinder_sculpt smooth, detail_smooth, and inflate."""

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


def digest(client: McpClient, name: str, *, outside: bool = False) -> str:
    which = "outside" if outside else "all"
    return client.python(
        "import hashlib\n"
        "import numpy as np\n"
        "import blinder\n"
        f"obj = blinder.data.objects[{name!r}]\n"
        "count = len(obj.data.vertices)\n"
        "coords = np.empty((count, 3), dtype=np.float32)\n"
        "obj.data.vertices.foreach_get('co', coords.ravel())\n"
        f"chosen = coords[coords[:, 0] > 1e-5] if {outside!r} else coords\n"
        "result = hashlib.sha256(np.ascontiguousarray(chosen).tobytes()).hexdigest()\n"
    )


def run(binary: str) -> None:
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = client.call("tools/list")["result"]["tools"]
        listed = next(item for item in tools if item["name"] == "blinder_sculpt")
        text = listed["description"]
        for phrase in ("laplacian", "taubin", "frequency_split", "amount_m", "volume_pct", "keep_out", "dry_run"):
            assert phrase in text, phrase

        client.python(
            "import blinder\n"
            "blinder.clear_scene()\n"
            "blinder.create_uv_sphere('Inflate', segments=160, rings=80, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Volume', segments=160, rings=80, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Taubin', segments=160, rings=80, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Dry', segments=64, rings=32, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Region', segments=64, rings=32, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Keep', segments=64, rings=32, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Clamp', segments=64, rings=32, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Check', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Skip', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Abort', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Detail', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_empty('Marker')\n"
        )

        inflated = sculpt(
            client,
            object="Inflate",
            ops=[{"op": "inflate", "amount_m": 0.01}],
            checkpoint=False,
        )
        assert inflated["ok"] is True and inflated["committed"] is True, inflated
        assert inflated["device"]["used"] == "cpu" and inflated["device"]["queued_ms"] == 0
        assert inflated["epoch"] == 0
        max_disp = inflated["stats"]["displacement"]["max_m"]
        assert abs(max_disp - 0.01) <= 0.0001, inflated["stats"]
        analytic = (4.0 / 3.0) * math.pi * (0.51 ** 3)
        inflate_after = inflated["stats"]["volume"]["after_m3"]
        assert abs(inflate_after - analytic) / analytic < 0.01, (inflate_after, analytic)
        assert inflated["stats"]["foldovers"]["new"] == 0
        assert all(item["guard"] != "foldover" for item in inflated["guards"]["tripped"])

        grown = sculpt(
            client,
            object="Volume",
            ops=[{"op": "inflate", "volume_pct": 10}],
            checkpoint=False,
        )
        assert grown["ok"] is True, grown
        before = grown["stats"]["volume"]["before_m3"]
        target = before * 1.10
        achieved = grown["stats"]["volume"]["after_m3"]
        assert abs(achieved - target) / abs(target) < 0.005, (achieved, target)

        smoothed = sculpt(
            client,
            object="Taubin",
            ops=[{"op": "smooth", "method": "taubin", "iterations": 4}],
            checkpoint=False,
        )
        assert smoothed["ok"] is True, smoothed
        before = smoothed["stats"]["volume"]["before_m3"]
        after = smoothed["stats"]["volume"]["after_m3"]
        assert abs(after - before) / abs(before) < 0.005, (before, after)
        assert smoothed["stats"]["foldovers"]["new"] == 0
        assert all(item["guard"] != "foldover" for item in smoothed["guards"]["tripped"])

        lap = sculpt(
            client,
            object="Taubin",
            ops=[{"op": "smooth", "method": "laplacian", "iterations": 2, "lambda": 0.5}],
            checkpoint=False,
        )
        assert lap["ok"] is True and lap["stats"]["displacement"]["verts_moved"] > 0, lap

        dry_before = digest(client, "Dry")
        dry = sculpt(client, object="Dry", ops=[{"op": "inflate", "amount_m": 0.01}], dry_run=True)
        assert dry["ok"] is True and dry["committed"] is False and dry["checkpoint"] is None, dry
        assert abs(dry["stats"]["displacement"]["max_m"] - 0.01) <= 0.0001, dry["stats"]
        assert digest(client, "Dry") == dry_before

        all_before = digest(client, "Region")
        outside_before = client.python(
            "import hashlib\n"
            "import numpy as np\n"
            "import blinder\n"
            "obj = blinder.data.objects['Region']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float32)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "outside = np.flatnonzero(coords[:, 0] > 1e-6)\n"
            "chosen = np.ascontiguousarray(coords[outside])\n"
            "result = {'count': int(outside.size), 'hash': hashlib.sha256(chosen.tobytes()).hexdigest()}\n"
        )
        region = sculpt(
            client,
            object="Region",
            ops=[{
                "op": "inflate",
                "amount_m": 0.01,
                "region": {"volume": {"half_space": {"point": [0, 0, 0], "normal": [1, 0, 0]}}},
            }],
            checkpoint=False,
        )
        assert region["ok"] is True, region
        # Indices come from a twin sphere that was never sculpted, so a vertex
        # that starts on the plane and then crosses x=0 stays out of the set.
        client.python(
            "import blinder\n"
            "blinder.create_uv_sphere('RegionFresh', segments=64, rings=32, radius=0.5, calc_uvs=False)\n"
            "result = True\n"
        )
        outside_after = client.python(
            "import hashlib\n"
            "import numpy as np\n"
            "import blinder\n"
            "fresh = blinder.data.objects['RegionFresh']\n"
            "sculpted = blinder.data.objects['Region']\n"
            "count = len(fresh.data.vertices)\n"
            "base = np.empty((count, 3), dtype=np.float32)\n"
            "now = np.empty((count, 3), dtype=np.float32)\n"
            "fresh.data.vertices.foreach_get('co', base.ravel())\n"
            "sculpted.data.vertices.foreach_get('co', now.ravel())\n"
            "outside = np.flatnonzero(base[:, 0] > 1e-6)\n"
            "chosen = np.ascontiguousarray(now[outside])\n"
            "result = {'count': int(outside.size), 'hash': hashlib.sha256(chosen.tobytes()).hexdigest()}\n"
        )
        assert outside_before["count"] > 10 and outside_after["count"] == outside_before["count"]
        assert outside_after["hash"] == outside_before["hash"]
        assert digest(client, "Region") != all_before

        keep_before = digest(client, "Keep")
        kept = sculpt(
            client,
            object="Keep",
            ops=[{"op": "inflate", "amount_m": 0.01}],
            guards={"keep_out": {"volume": {"sphere": {"center": [0, 0, 0], "radius": 0.25}}}},
            checkpoint=False,
        )
        assert kept["ok"] is True, kept
        assert any(item["guard"] == "keep_out" and item["action"] == "clamped" for item in kept["guards"]["tripped"])
        inside = client.python(
            "import hashlib\n"
            "import numpy as np\n"
            "import blinder\n"
            "obj = blinder.data.objects['Keep']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float32)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "radius = np.linalg.norm(coords, axis=1)\n"
            "held = coords[radius <= 0.25]\n"
            "result = {'count': int(held.shape[0]), 'hash': hashlib.sha256(np.ascontiguousarray(held).tobytes()).hexdigest()}\n"
        )
        # The held vertices were inside the original sphere of radius 0.5, so a 0.25 cut is non-empty.
        assert inside["count"] > 10, inside
        fresh = client.python(
            "import hashlib\n"
            "import numpy as np\n"
            "import blinder\n"
            "blinder.create_uv_sphere('KeepFresh', segments=64, rings=32, radius=0.5, calc_uvs=False)\n"
            "obj = blinder.data.objects['KeepFresh']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float32)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "held = coords[np.linalg.norm(coords, axis=1) <= 0.25]\n"
            "result = hashlib.sha256(np.ascontiguousarray(held).tobytes()).hexdigest()\n"
        )
        assert inside["hash"] == fresh, (inside, fresh)
        assert digest(client, "Keep") != keep_before

        clamped = sculpt(
            client,
            object="Clamp",
            ops=[{"op": "inflate", "amount_m": 0.01}],
            guards={"max_displacement_m": 0.004},
            checkpoint=False,
        )
        assert clamped["ok"] is True, clamped
        assert clamped["stats"]["displacement"]["max_m"] <= 0.004 + 1e-8
        assert any(
            item["guard"] == "max_displacement_m" and item["action"] == "clamped"
            for item in clamped["guards"]["tripped"]
        )

        check_before = digest(client, "Check")
        checked = sculpt(
            client,
            object="Check",
            ops=[{"op": "inflate", "amount_m": 0.01}],
            request_id="core",
        )
        assert checked["ok"] is True and checked["committed"] is True, checked
        assert checked["checkpoint"]["name"] == "sculpt:core", checked["checkpoint"]
        assert digest(client, "Check") != check_before
        client.tool("blinder_checkpoint_restore", {"name": "sculpt:core"})
        assert digest(client, "Check") == check_before

        long_name = "s" * 64
        long_before = digest(client, "Abort")
        too_long = sculpt(
            client,
            object="Abort",
            ops=[{"op": "inflate", "amount_m": 0.01}],
            checkpoint=long_name,
        )
        assert too_long["ok"] is False and too_long["error"]["code"] == "INVALID_PARAM", too_long
        assert digest(client, "Abort") == long_before

        empty = {
            "op": "inflate",
            "amount_m": 0.01,
            "region": {"volume": {"sphere": {"center": [5, 5, 5], "radius": 0.01}}},
        }
        aborted = sculpt(client, object="Abort", ops=[empty, {"op": "inflate", "amount_m": 0.01}])
        assert aborted["ok"] is False and aborted["error"]["code"] == "REGION_EMPTY", aborted
        assert digest(client, "Abort") == long_before

        skipped = sculpt(
            client,
            object="Skip",
            ops=[empty, {"op": "inflate", "amount_m": 0.01, "label": "second"}],
            on_error="skip_op",
            checkpoint=False,
        )
        assert skipped["ok"] is True and skipped["committed"] is True, skipped
        assert skipped["per_op"][0]["skipped"] is True
        assert skipped["per_op"][1]["label"] == "second"
        assert skipped["stats"]["displacement"]["verts_moved"] > 0

        detail_before = digest(client, "Detail")
        held_detail = sculpt(
            client,
            object="Detail",
            ops=[{"op": "detail_smooth", "cutoff": 0.25, "strength": 0}],
            checkpoint=False,
        )
        assert held_detail["ok"] is True, held_detail
        assert digest(client, "Detail") == detail_before
        moved = sculpt(
            client,
            object="Detail",
            ops=[{"op": "detail_smooth", "method": "frequency_split", "cutoff": 0.25, "strength": 1}],
            checkpoint=False,
        )
        assert moved["ok"] is True and moved["stats"]["displacement"]["verts_moved"] > 0, moved

        unknown = sculpt(client, object="Detail", ops=[{"op": "nope"}], checkpoint=False)
        assert unknown["ok"] is False and unknown["error"]["code"] == "INVALID_PARAM", unknown
        assert "smooth" in unknown["error"]["details"]["valid_ops"]
        missing = sculpt(client, object="NoSuch", ops=[{"op": "inflate", "amount_m": 0.01}], checkpoint=False)
        assert missing["ok"] is False and missing["error"]["code"] == "OBJECT_NOT_FOUND", missing
        not_mesh = sculpt(client, object="Marker", ops=[{"op": "inflate", "amount_m": 0.01}], checkpoint=False)
        assert not_mesh["ok"] is False and not_mesh["error"]["code"] == "NOT_A_MESH", not_mesh
        is_error, extra = client.tool_raw(
            "blinder_sculpt",
            {"object": "Detail", "ops": [{"op": "inflate", "amount_m": 0.01}], "nope": 1},
        )
        assert is_error is True and "nope" in extra["error"]

        print(
            f"sculpt_core inflate_max_m {max_disp:.6f}"
            f" volume_ratio {inflate_after / analytic:.6f}"
            f" taubin_volume_ratio {smoothed['stats']['volume']['after_m3'] / smoothed['stats']['volume']['before_m3']:.6f}"
            f" volume_pct_ratio {achieved / target:.6f}"
        )
    finally:
        client.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: sculpt_core_test.py <blinder>")
    run(sys.argv[1])
