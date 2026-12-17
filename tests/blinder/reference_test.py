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


_FRAMING_PROOF = r"""
import numpy as np
from blinder.reference_fit import _fit_moments, _silhouette, _warp_candidate

def studio(h, w, rect):
    image = np.full((h, w, 4), 0.08, dtype=np.float64)
    image[..., 3] = 1.0
    y0, y1, x0, x1 = rect
    image[y0:y1, x0:x1, :3] = 0.9
    return image

def cutout(h, w, rect):
    image = np.zeros((h, w, 4), dtype=np.float64)
    y0, y1, x0, x1 = rect
    image[y0:y1, x0:x1, :3] = 0.9
    image[y0:y1, x0:x1, 3] = 1.0
    return image

rendered = studio(64, 64, (16, 48, 16, 48))
reference = cutout(48, 64, (8, 28, 10, 30))
render_mask = _silhouette(rendered)
reference_mask = _silhouette(reference)
luma = rendered[..., :3] @ np.array((0.2126, 0.7152, 0.0722))
old_render = luma >= 0.02
old_ref = reference[..., 3] >= 0.5
rows = (np.arange(64) + 0.5) * 48.0 / 64.0 - 0.5
cols = (np.arange(64) + 0.5) * 64.0 / 64.0 - 0.5
yi = np.clip(np.rint(rows).astype(np.int64), 0, 47)
xi = np.clip(np.rint(cols).astype(np.int64), 0, 63)
stretched = old_ref[yi][:, xi]
old_inter = int(np.count_nonzero(stretched & old_render))
old_union = int(np.count_nonzero(stretched | old_render))
scale, translation = _fit_moments(reference_mask, render_mask)
_rgb, warped = _warp_candidate(rendered[:, :, :3], render_mask, float(scale), translation, reference_mask.shape[:2])
intersection = int(np.count_nonzero(reference_mask & warped))
union = int(np.count_nonzero(reference_mask | warped))
# A binary mask whose subject crosses the top and bottom edges. Counting that
# edge as backdrop noise used to erase the mask (0 foreground pixels).
touched = np.zeros((32, 48, 4), dtype=np.float64)
touched[..., 3] = 1.0
touched[:, 12:36, :3] = 1.0
touched_mask = _silhouette(touched)
result = {
    "backdrop_pixels": int(render_mask[0].sum() + render_mask[-1].sum() + render_mask[:, 0].sum() + render_mask[:, -1].sum()),
    "old_iou": old_inter / old_union,
    "iou": intersection / union,
    "border_subject_pixels": int(np.count_nonzero(touched_mask)),
    "border_background_pixels": int(np.count_nonzero(~touched_mask)),
}
"""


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

        # Studio gray (0.08) used to count as foreground under luma >= 0.02, so a
        # subject that covered ~12% of a stretched frame scored IoU 0.12.
        framed = client.tool(
            "blinder_run_python",
            {"code": _FRAMING_PROOF, "timeout_s": 60},
        )
        assert framed["ok"] is True, framed
        assert framed["result"]["backdrop_pixels"] == 0, framed["result"]
        assert framed["result"]["old_iou"] < 0.2, framed["result"]
        assert framed["result"]["iou"] > 0.95, framed["result"]
        assert framed["result"]["border_subject_pixels"] == 32 * 24, framed["result"]
        assert framed["result"]["border_background_pixels"] == 32 * 24, framed["result"]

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
        assert same["comparison"]["fit"]["source"] == "mask_moments", same["comparison"]
        assert abs(same["comparison"]["fit"]["scale"] - 1.0) < 1e-3, same["comparison"]["fit"]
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
        assert mismatch["comparison"]["fit"]["source"] == "mask_moments", mismatch["comparison"]
        # 64x64 against 48x32. Uniform scale and centroid alignment, not a stretch.
        assert mismatch["comparison"]["silhouette_iou"] > 0.6, mismatch["comparison"]
        assert "resampled" not in mismatch["comparison"], mismatch["comparison"]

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
