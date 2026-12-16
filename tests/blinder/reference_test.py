#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""blinder_reference plus render_view compare_to returns silhouette IoU.

A second render of the same mesh matches the registered reference. A sphere
does not.

Usage:
    python3 tests/blinder/reference_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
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
        resp = json.loads(line)
        assert resp.get("id") == self._id, resp
        return resp

    def notify(self, method: str) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any] | None = None, *, expect_error: bool = False) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, resp
        res = resp["result"]
        payload = json.loads(res["content"][0]["text"])
        if expect_error:
            assert res["isError"] is True, payload
        else:
            assert res["isError"] is False, payload
        return payload

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                if self.proc.stdin is not None and not self.proc.stdin.closed:
                    self.proc.stdin.close()
                self.proc.wait(timeout=15)
            except Exception:
                self.proc.kill()
                self.proc.wait(timeout=10)


def _render(client: McpClient, path: str, target: str, *, compare_to: str | None = None) -> dict[str, Any]:
    args: dict[str, Any] = {
        "filepath": path,
        "targets": [target],
        "view": "front",
        "resolution": [64, 64],
        "samples": 1,
        "device": "CPU",
        "mode": "object_id",
        "transparent": True,
        "inline_image": False,
        "auto_light": False,
    }
    if compare_to is not None:
        args["compare_to"] = compare_to
    return client.tool("blinder_render_view", args)


def test_reference_iou(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    tmp = tempfile.mkdtemp(prefix="blinder_reference_")
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "reference-iou", "version": "1.0"},
            },
        )
        assert "result" in init, init
        client.notify("notifications/initialized")
        names = {tool["name"] for tool in client.call("tools/list")["result"]["tools"]}
        assert "blinder_reference" in names
        schema = next(tool for tool in client.call("tools/list")["result"]["tools"] if tool["name"] == "blinder_render_view")
        assert "compare_to" in schema["inputSchema"]["properties"]

        missing = client.tool(
            "blinder_reference",
            {"object": "Cube", "view": "front", "filepath": os.path.join(tmp, "missing.png")},
            expect_error=True,
        )
        assert "missing.png" in missing["error"], missing

        made = client.tool(
            "blinder_run_python",
            {
                "code": (
                    "import blinder\n"
                    "blinder.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 0))\n"
                    "cube = blinder.context.active_object\n"
                    "cube.name = 'Cube'\n"
                    "result = cube.name\n"
                )
            },
        )
        assert made["ok"] is True and made["result"] == "Cube", made

        reference_path = os.path.join(tmp, "cube_front.png")
        same_path = os.path.join(tmp, "cube_front_again.png")
        sphere_path = os.path.join(tmp, "sphere_front.png")
        first = _render(client, reference_path, "Cube")
        assert os.path.isfile(reference_path) and first["view"]["bytes"] > 0, first

        registered = client.tool(
            "blinder_reference",
            {"object": "Cube", "view": "front", "filepath": reference_path},
        )
        assert registered["object"] == "Cube" and registered["view"] == "front", registered
        assert registered["width"] == 64 and registered["height"] == 64, registered

        same = _render(client, same_path, "Cube", compare_to="Cube")
        same_iou = same["comparison"]["silhouette_iou"]
        assert same["comparison"]["reference"] == os.path.abspath(reference_path), same["comparison"]
        assert same["comparison"]["reference_pixels"] > 100, same["comparison"]
        assert same_iou >= 0.98, same["comparison"]
        assert "resampled" not in same["comparison"], same["comparison"]

        mismatch_path = os.path.join(tmp, "cube_mismatch.png")
        mismatch = client.tool(
            "blinder_render_view",
            {
                "filepath": mismatch_path,
                "targets": ["Cube"],
                "view": "front",
                "resolution": [48, 32],
                "samples": 1,
                "device": "CPU",
                "mode": "object_id",
                "transparent": True,
                "inline_image": False,
                "auto_light": False,
                "compare_to": "Cube",
            },
        )
        assert mismatch["comparison"]["resampled"] is True, mismatch["comparison"]
        # 64x64 against 48x32 stretches the silhouette. The overlap stays real.
        assert mismatch["comparison"]["silhouette_iou"] > 0.6, mismatch["comparison"]

        swapped = client.tool(
            "blinder_run_python",
            {
                "code": (
                    "import blinder\n"
                    "cube = blinder.data.objects['Cube']\n"
                    "blinder.data.objects.remove(cube, do_unlink=True)\n"
                    "blinder.ops.mesh.primitive_uv_sphere_add(radius=1.0, location=(0, 0, 0))\n"
                    "sphere = blinder.context.active_object\n"
                    "sphere.name = 'Sphere'\n"
                    "result = sphere.name\n"
                )
            },
        )
        assert swapped["ok"] is True and swapped["result"] == "Sphere", swapped

        other = _render(client, sphere_path, "Sphere", compare_to="Cube")
        other_iou = other["comparison"]["silhouette_iou"]
        assert other_iou <= 0.92, other["comparison"]
        assert other_iou < same_iou - 0.05, (same_iou, other_iou)
        print(f"[PASS] reference silhouette IoU cube={same_iou:.4f} sphere={other_iou:.4f}")
    finally:
        client.close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_reference_iou(args.blinder_bin)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
