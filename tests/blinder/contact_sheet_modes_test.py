#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Turntable views and heatmap shading for blinder_contact_sheet."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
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

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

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


_SETUP = r"""
import numpy as np
import blinder

blinder.clear_scene()
sphere = blinder.create_uv_sphere("Sphere", radius=0.5, segments=24, rings=12, calc_uvs=False)
count = len(sphere.data.vertices)
coords = np.empty((count, 3), dtype=np.float64)
sphere.data.vertices.foreach_get("co", coords.ravel())
base = coords.astype(np.float32)
attr = sphere.data.attributes.new(name=".sculpt_base", type="FLOAT_VECTOR", domain="POINT")
attr.data.foreach_set("vector", np.ascontiguousarray(base).ravel())
coords[coords[:, 0] > 0.15, 0] += 0.08
heat = (coords[:, 2] - coords[:, 2].min()) / max(float(coords[:, 2].max() - coords[:, 2].min()), 1e-9)
hattr = sphere.data.attributes.new(name="heat", type="FLOAT", domain="POINT")
hattr.data.foreach_set("value", np.ascontiguousarray(heat, dtype=np.float32))
sphere.data.vertices.foreach_set("co", np.ascontiguousarray(coords, dtype=np.float32).ravel())
sphere.data.update()
result = {"verts": int(count), "disp": float(np.linalg.norm(coords - base, axis=1).max())}
"""

_ANALYZE = r"""
import numpy as np
import blinder

img = blinder.data.images.load(PATH, check_existing=False)
try:
    w, h = img.size[0], img.size[1]
    buf = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    arr = np.flipud(buf.reshape((h, w, 4)))[:, :, :3].copy()
finally:
    blinder.data.images.remove(img)

def crop(rect):
    x, y, cw, ch = rect
    return arr[y:y + ch, x:x + cw]

cells = [crop(rect) for rect in RECTS]
stds = [float(cell.std()) for cell in cells]
# Turbo heatmaps are chromatic: channel ranges differ on a non-uniform field.
chroma = []
for cell in cells:
    chroma.append(float(np.max(cell.max(axis=(0, 1)) - cell.min(axis=(0, 1)))))
diffs = []
for index in range(1, len(cells)):
    diffs.append(float(np.abs(cells[0] - cells[index]).mean()))
result = {
    "size": [int(w), int(h)],
    "bytes": int(__import__("os").path.getsize(PATH)),
    "stds": stds,
    "chroma": chroma,
    "view_diffs": diffs,
    "heat_std": float(cells[0].std()) if cells else 0.0,
    "heat_chroma": float(np.mean(np.abs(cells[0][:, :, 0] - cells[0][:, :, 2]))) if cells else 0.0,
}
"""


def _analyze(path: str, rects: list) -> str:
    return f"PATH = {path!r}\nRECTS = {json.loads(json.dumps(rects))!r}\n" + _ANALYZE


def test_modes(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="contact_sheet_modes_")
    client = McpClient(blinder_bin)
    try:
        client.call("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "contact-sheet-modes-test", "version": "1"},
        })
        client.notify("notifications/initialized")

        tools = client.call("tools/list")["result"]["tools"]
        listed = next(tool for tool in tools if tool["name"] == "blinder_contact_sheet")
        description = listed["description"].lower()
        assert "turntable" in description and "heatmap" in description, description
        assert "later. returns invalid_param" not in listed["inputSchema"]["properties"]["turntable"]["description"].lower()
        assert "later. returns invalid_param" not in listed["inputSchema"]["properties"]["heatmap"]["description"].lower()

        setup = client.python(_SETUP)
        assert setup["disp"] > 0.05, setup

        layout = {"columns": 4, "cell_px": [64, 64], "gap_px": 4, "margin_px": 4}
        turn_path = os.path.join(tmp, "turntable.png")
        turned = client.tool("blinder_contact_sheet", {
            "items": ["Sphere"],
            "turntable": {"frames": 4, "elevation_deg": 15, "start_azimuth_deg": 0},
            "layout": layout,
            "samples": 4,
            "labels": {"show": False},
            "output": {"path": turn_path},
        })
        assert turned["ok"] is True, turned
        assert os.path.isfile(turn_path) and os.path.getsize(turn_path) > 0
        assert len(turned["layout"]["cells"]) == 4, turned["layout"]
        cameras = turned["setup"]["cameras"]
        assert len(cameras) == 4, cameras
        azimuths = [cam["azimuth_deg"] for cam in cameras]
        assert azimuths == [0.0, 90.0, 180.0, 270.0], azimuths
        assert all(abs(cam["elevation_deg"] - 15.0) < 1e-9 for cam in cameras), cameras
        turn_stats = client.python(_analyze(turn_path, [cell["rect"] for cell in turned["layout"]["cells"]]))
        print(f"turntable bytes={turn_stats['bytes']} stds={turn_stats['stds']} diffs={turn_stats['view_diffs']}")
        assert turn_stats["bytes"] > 0
        assert all(value > 0.01 for value in turn_stats["stds"]), turn_stats
        assert any(value > 0.005 for value in turn_stats["view_diffs"]), turn_stats

        view_path = os.path.join(tmp, "view_turntable.png")
        viewed = client.tool("blinder_contact_sheet", {
            "items": ["Sphere"],
            "views": [{"turntable": {"frames": 4, "elevation_deg": 0, "start_azimuth_deg": 45}}],
            "layout": layout,
            "samples": 4,
            "dry_run": True,
            "output": {"path": view_path},
        })
        assert viewed["ok"] is True, viewed
        assert [cam["azimuth_deg"] for cam in viewed["setup"]["cameras"]] == [45.0, 135.0, 225.0, 315.0]

        heat_path = os.path.join(tmp, "heatmap.png")
        heated = client.tool("blinder_contact_sheet", {
            "items": ["Sphere"],
            "views": [{"preset": "front"}],
            "heatmap": {"mode": "displacement", "palette": "turbo"},
            "layout": {"cell_px": [64, 64], "gap_px": 4, "margin_px": 4},
            "samples": 4,
            "labels": {"show": False},
            "output": {"path": heat_path},
        })
        assert heated["ok"] is True, heated
        assert heated["setup"]["mode"] == "heatmap", heated["setup"]
        assert os.path.isfile(heat_path) and os.path.getsize(heat_path) > 0
        heat_stats = client.python(_analyze(heat_path, [heated["layout"]["cells"][0]["rect"]]))
        print(
            f"heatmap bytes={heat_stats['bytes']} std={heat_stats['heat_std']} "
            f"chroma={heat_stats['heat_chroma']}"
        )
        assert heat_stats["heat_std"] > 0.02, heat_stats
        assert heat_stats["heat_chroma"] > 0.01, heat_stats

        attr_path = os.path.join(tmp, "attr.png")
        attributed = client.tool("blinder_contact_sheet", {
            "items": ["Sphere"],
            "views": [{"preset": "front"}],
            "shading": {"mode": "heatmap", "attribute": "heat", "palette": "turbo"},
            "layout": {"cell_px": [64, 64]},
            "samples": 4,
            "output": {"path": attr_path},
        })
        assert attributed["ok"] is True, attributed
        attr_stats = client.python(_analyze(attr_path, [attributed["layout"]["cells"][0]["rect"]]))
        assert attr_stats["heat_std"] > 0.02, attr_stats

        leftover = client.python(
            "import blinder\n"
            "obj = blinder.data.objects['Sphere']\n"
            "result = obj.data.attributes.get('.blinder_contact_heatmap') is None\n"
        )
        assert leftover is True
    finally:
        client.close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: contact_sheet_modes_test.py BLINDER", file=sys.stderr)
        return 2
    blinder_bin = os.path.abspath(sys.argv[1])
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 1
    test_modes(blinder_bin)
    print("[PASS] contact_sheet_modes_test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
