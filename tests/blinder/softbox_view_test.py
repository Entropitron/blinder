#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A softbox cyclorama stays in front of a rear three-quarter camera.

Usage:
    python3 tests/blinder/softbox_view_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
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

    def tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, resp
        res = resp["result"]
        payload = json.loads(res["content"][0]["text"])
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


def test_softbox_rear_view(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    tmp = tempfile.mkdtemp(prefix="blinder_softbox_")
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "softbox-view", "version": "1.0"},
            },
        )
        assert "result" in init, init
        client.notify("notifications/initialized")

        made = client.tool(
            "blinder_run_python",
            {
                "code": (
                    "import blinder\n"
                    "hero = blinder.create_uv_sphere('Hero', radius=0.35, segments=24, rings=12, location=(0.0, 0.0, 0.4))\n"
                    "mat = blinder.create_pbr_material('HeroMat', base_color=(0.75, 0.22, 0.16, 1.0), roughness=0.35)\n"
                    "blinder.assign_material(hero, mat)\n"
                    "result = hero.name\n"
                )
            },
        )
        assert made["ok"] is True and made["result"] == "Hero", made

        setup = client.tool(
            "blinder_setup_lighting",
            {
                "action": "setup",
                "preset": "softbox_product",
                "targets": ["Hero"],
                "backdrop": True,
            },
        )
        assert setup["preset"] == "softbox_product", setup
        assert setup["backdrop_object"], setup

        rendered = client.tool(
            "blinder_render_multiview",
            {
                "output_dir": tmp,
                "targets": ["Hero"],
                "views": [{"name": "rear_three_quarter", "azimuth_deg": 145, "elevation_deg": 15}],
                "resolution": [64, 64],
                "samples": 8,
                "contact_sheet": False,
                "inline_image": False,
                "auto_light": False,
            },
        )
        view = rendered["views"][0]
        assert view["azimuth_deg"] == 145 and view["elevation_deg"] == 15, view
        image_path = view["filepath"]
        assert os.path.isfile(image_path), image_path

        stats = client.tool(
            "blinder_run_python",
            {
                "code": (
                    "import math\n"
                    "import blinder\n"
                    "import numpy as np\n"
                    f"img = blinder.data.images.load({image_path!r}, check_existing=False)\n"
                    "w, h = int(img.size[0]), int(img.size[1])\n"
                    "buf = np.empty(w * h * 4, dtype=np.float32)\n"
                    "img.pixels.foreach_get(buf)\n"
                    "pix = buf.reshape((h, w, 4))\n"
                    "lum = 0.2126 * pix[:, :, 0] + 0.7152 * pix[:, :, 1] + 0.0722 * pix[:, :, 2]\n"
                    "cove = next(obj for obj in blinder.data.objects if obj.get('blinder_cyclorama'))\n"
                    "yaw = math.degrees(cove.rotation_euler.z)\n"
                    "result = {'mean': float(lum.mean()), 'max': float(lum.max()), 'yaw_deg': float(yaw)}\n"
                    "blinder.data.images.remove(img)\n"
                )
            },
        )
        assert stats["ok"] is True, stats
        result = stats["result"]
        assert result["mean"] > 0.05, result
        assert result["max"] > 0.2, result
        assert abs(result["yaw_deg"] - 145.0) < 0.05, result
        print(
            f"[PASS] test_softbox_rear_view: mean {result['mean']:.3f} max {result['max']:.3f} "
            f"yaw {result['yaw_deg']:.2f}"
        )
    finally:
        client.close()
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    test_softbox_rear_view(args.blinder)


if __name__ == "__main__":
    main()
