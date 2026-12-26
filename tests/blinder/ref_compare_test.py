#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for the blinder_ref_compare tool.

There is no local blinder binary in the unit checkout. This file is the proof
the plan names; py_compile is the local check. It is not claimed to have run.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from typing import Any

PX = 64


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


_DIGEST = r"""
import hashlib
import numpy as np
import blinder

obj = blinder.data.objects["RefCube"]
count = len(obj.data.vertices)
coords = np.empty(count * 3, dtype=np.float32)
obj.data.vertices.foreach_get("co", coords)
result = {"digest": hashlib.sha256(coords.tobytes()).hexdigest(), "verts": count,
          "location": [float(a) for a in obj.location]}
"""

_SETUP = r"""
import blinder

blinder.clear_scene()
cube = blinder.create_cube("RefCube", size=1.0)
cube.location = (0.0, 0.0, 0.0)
result = {"verts": len(cube.data.vertices)}
"""

# Shifts a rendered PNG by (DX, DY) pixels, right and down positive, padding
# with transparent black, and saves it. The analytic overlap is computed from
# the actual masks with the same rule compare_images uses on an image whose
# alpha varies: foreground is alpha >= 0.5. Thresholding makes the mask binary
# even though the render edge is antialiased.
_SHIFT = r"""
import numpy as np
import blinder

def load_top_down(path):
    img = blinder.data.images.load(path, check_existing=False)
    try:
        w, h = img.size[0], img.size[1]
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return np.flipud(buf.reshape((h, w, 4))).copy()
    finally:
        blinder.data.images.remove(img)

def shift(arr, dx, dy):
    out = np.zeros_like(arr)
    h, w = arr.shape[:2]
    ys = slice(max(dy, 0), h + min(dy, 0))
    yd = slice(max(-dy, 0), h + min(-dy, 0))
    xs = slice(max(dx, 0), w + min(dx, 0))
    xd = slice(max(-dx, 0), w + min(-dx, 0))
    out[ys, xs] = arr[yd, xd]
    return out

def save_top_down(path, arr):
    h, w = arr.shape[:2]
    img = blinder.data.images.new("__ref_compare_shift", width=w, height=h, alpha=True)
    try:
        img.colorspace_settings.name = "Non-Color"
        img.pixels.foreach_set(np.ascontiguousarray(np.flipud(arr), dtype=np.float32).ravel())
        img.filepath_raw = path
        img.file_format = "PNG"
        img.save()
    finally:
        blinder.data.images.remove(img)

src = load_top_down(SRC)
alpha = src[:, :, 3]
assert float(alpha.min()) < 0.99, "render has no transparent background"
moved = shift(src, DX, DY)
save_top_down(DST, moved)
mask_a = src[:, :, 3] >= 0.5
mask_b = moved[:, :, 3] >= 0.5
inter = int(np.count_nonzero(mask_a & mask_b))
union = int(np.count_nonzero(mask_a | mask_b))
result = {"intersection": inter, "union": union, "area": int(np.count_nonzero(mask_a)),
          "iou": inter / union, "width": int(src.shape[1]), "height": int(src.shape[0])}
"""


def test_ref_compare(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    work = tempfile.mkdtemp(prefix="ref_compare_test_")
    try:
        client.call("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "ref-compare-test", "version": "1"},
        })
        client.notify("notifications/initialized")

        # 1. Listed, and the description names the two things it measures.
        tools = client.call("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in tools}
        assert "blinder_ref_compare" in names
        listed = next(tool for tool in tools if tool["name"] == "blinder_ref_compare")
        description = listed["description"].lower()
        for word in ("silhouette", "landmark"):
            assert word in description, description

        client.python(_SETUP)
        before = client.python(_DIGEST)

        render_path = os.path.join(work, "cube.png")
        client.tool("blinder_render_view", {
            "filepath": render_path,
            "targets": ["RefCube"],
            "resolution": [PX, PX],
            "samples": 1,
            "transparent": True,
            "inline_image": False,
        })
        assert os.path.isfile(render_path)

        # 2. The cube render against itself, no new alignment: IoU is exactly 1.
        same = client.tool("blinder_ref_compare", {
            "reference": {"image": render_path},
            "candidate": render_path,
            "align": "none",
            "request_id": "same-1",
        })
        assert same["ok"] is True, same
        assert same["committed"] is False
        assert same["request_id"] == "same-1"
        print(f"self silhouette_iou={same['silhouette_iou']}")
        assert same["silhouette_iou"] == 1.0
        assert same["offset_px"] == [0.0, 0.0]
        assert same["fit"]["source"] == "identity", same["fit"]
        assert same["fit"]["enabled"] is False

        half_path = os.path.join(work, "cube_half.png")
        client.python(
            "import numpy as np\n"
            "import blinder\n"
            f"src = {render_path!r}\n"
            f"dst = {half_path!r}\n"
            "img = blinder.data.images.load(src, check_existing=False)\n"
            "try:\n"
            "    w, h = int(img.size[0]), int(img.size[1])\n"
            "    buf = np.empty(w * h * 4, dtype=np.float32)\n"
            "    img.pixels.foreach_get(buf)\n"
            "    rgba = np.flipud(buf.reshape((h, w, 4)))\n"
            "finally:\n"
            "    blinder.data.images.remove(img)\n"
            "half_h, half_w = h // 2, w // 2\n"
            "ys = np.clip(np.rint((np.arange(half_h) + 0.5) * h / half_h - 0.5).astype(int), 0, h - 1)\n"
            "xs = np.clip(np.rint((np.arange(half_w) + 0.5) * w / half_w - 0.5).astype(int), 0, w - 1)\n"
            "small = rgba[ys][:, xs]\n"
            "out = blinder.data.images.new('__half', width=half_w, height=half_h, alpha=True)\n"
            "try:\n"
            "    out.colorspace_settings.name = 'Non-Color'\n"
            "    out.pixels.foreach_set(np.ascontiguousarray(np.flipud(small), dtype=np.float32).ravel())\n"
            "    out.filepath_raw = dst\n"
            "    out.file_format = 'PNG'\n"
            "    out.save()\n"
            "finally:\n"
            "    blinder.data.images.remove(out)\n"
            "result = {'width': half_w, 'height': half_h}\n"
        )
        resized = client.tool("blinder_ref_compare", {
            "reference": {"image": render_path},
            "candidate": half_path,
            "align": "none",
        })
        assert resized["ok"] is True, resized
        assert resized["fit"]["source"] == "resample", resized["fit"]
        assert resized["fit"]["enabled"] is False
        assert resized["offset_px"] == [0.0, 0.0]
        assert resized["silhouette_iou"] > 0.9, resized["silhouette_iou"]

        # Same, but the tool renders the object itself and compares that
        # render to the reference PNG.
        rendered = client.tool("blinder_ref_compare", {
            "object": "RefCube",
            "reference": {"image": render_path},
            "align": "none",
        })
        assert rendered["ok"] is True, rendered
        assert rendered["rendered"] is True
        print(f"rendered-vs-reference silhouette_iou={rendered['silhouette_iou']}")
        assert rendered["silhouette_iou"] == 1.0

        # 3. A hard integer shift. The expected IoU is intersection / union of
        # the two thresholded masks read from the actual pixels.
        dx, dy = 5, 3
        shifted_path = os.path.join(work, "cube_shift.png")
        analytic = client.python(
            f"SRC = {render_path!r}\nDST = {shifted_path!r}\nDX = {dx}\nDY = {dy}\n" + _SHIFT
        )
        assert analytic["width"] == PX and analytic["height"] == PX
        overlay_dir = os.path.join(work, "overlay")
        moved = client.tool("blinder_ref_compare", {
            "reference": {"image": render_path},
            "candidate": shifted_path,
            "align": "none",
            "overlay": overlay_dir,
        })
        assert moved["ok"] is True, moved
        print(f"shifted silhouette_iou tool={moved['silhouette_iou']} analytic={analytic['iou']}")
        assert abs(moved["silhouette_iou"] - analytic["iou"]) < 1e-6
        assert moved["silhouette_iou"] < 1.0
        assert moved["fit"]["enabled"] is False
        assert moved["offset_px"] == [0.0, 0.0]
        assert os.path.isdir(overlay_dir)

        # 4. Two landmarks, the candidate points moved by (+3, -2) px into the
        # reference. reference = scale * candidate + translation, so the
        # reported offset_px (fit.translation) equals [3, -2].
        lm_dx, lm_dy = 3.0, -2.0
        marks = [
            {"reference": [20.0 + lm_dx, 30.0 + lm_dy], "candidate": [20.0, 30.0]},
            {"reference": [44.0 + lm_dx, 36.0 + lm_dy], "candidate": [44.0, 36.0]},
        ]
        fitted = client.tool("blinder_ref_compare", {
            "reference": {"image": render_path, "landmarks": marks},
            "candidate": render_path,
            "align": "landmarks",
        })
        assert fitted["ok"] is True, fitted
        print(f"landmark offset_px={fitted['offset_px']} known={[lm_dx, lm_dy]}")
        # offset_px equals the known landmark offset [3, -2] (fit.translation)
        assert abs(fitted["offset_px"][0] - lm_dx) < 1e-6
        assert abs(fitted["offset_px"][1] - lm_dy) < 1e-6
        assert abs(fitted["fit"]["scale"] - 1.0) < 1e-9
        assert fitted["fit"]["translation"] == fitted["offset_px"]

        # 5. Failures. Unknown object is ok:false; an unknown key is an MCP error.
        missing = client.tool("blinder_ref_compare", {
            "object": "NoSuchMesh",
            "reference": {"image": render_path},
        })
        assert missing["ok"] is False
        assert missing["committed"] is False
        assert missing["error"]["code"] == "OBJECT_NOT_FOUND"
        camera_aligned = client.tool("blinder_ref_compare", {
            "reference": {"image": render_path},
            "candidate": shifted_path,
            "align": "camera",
        })
        assert camera_aligned["ok"] is True, camera_aligned
        assert camera_aligned["align"] == "camera"
        assert camera_aligned["align_source"] == "bbox"
        assert camera_aligned["silhouette_iou"] > moved["silhouette_iou"], camera_aligned

        for bad in ("fit",):
            later = client.tool("blinder_ref_compare", {
                "reference": {"image": render_path},
                "candidate": render_path,
                "align": bad,
            })
            assert later["ok"] is False
            assert later["error"]["code"] == "INVALID_PARAM"
            assert "later" in later["error"]["message"]
        is_error, _payload = client.tool_raw(
            "blinder_ref_compare",
            {"reference": {"image": render_path}, "candidate": render_path, "not_a_field": 1},
        )
        assert is_error is True

        # 6. Nothing moved.
        after = client.python(_DIGEST)
        assert after == before, (before, after)
    finally:
        client.close()


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: ref_compare_test.py BLINDER", file=sys.stderr)
        return 2
    blinder_bin = os.path.abspath(sys.argv[1])
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 1
    test_ref_compare(blinder_bin)
    print("[PASS] ref_compare_test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
