#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for sculpt heatmap and mask renders.

The fixture is one 24 by 4 grid. ``.sculpt_base`` is that grid with z = 0.
Position z is 0 on the left 40 percent and 0.01 m on the right 40 percent, so
a pixel inset from either silhouette end is a palette end rather than a
mid-ramp sample. The mask uses the same split, 0 on the left and 1 on the right.

Pixels are read back through ``blinder.data.images.load`` with Non-Color and
``is_data``, then ``pixels.foreach_get``. Gray ends must match within 2 levels
of 8-bit.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from typing import Any


WIDTH = 96
HEIGHT = 96
LEVELS = 2


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "600"],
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

    def python(self, code: str, timeout_s: float = 180) -> Any:
        payload = self.tool("blinder_run_python", {"code": code, "timeout_s": timeout_s})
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


def _near(pixel: list[int], expected: tuple[int, int, int]) -> bool:
    return all(abs(int(pixel[index]) - expected[index]) <= LEVELS for index in range(3))


def _state(client: McpClient) -> dict[str, Any]:
    return client.python(
        "import hashlib\n"
        "import numpy as np\n"
        "import blinder\n"
        "mesh = blinder.data.objects['Heat'].data\n"
        "count = len(mesh.vertices)\n"
        "coords = np.empty(count * 3, dtype=np.float32)\n"
        "base_data = np.empty(count * 3, dtype=np.float32)\n"
        "mask_data = np.empty(count, dtype=np.float32)\n"
        "if count:\n"
        "    mesh.vertices.foreach_get('co', coords)\n"
        "    mesh.attributes['.sculpt_base'].data.foreach_get('vector', base_data)\n"
        "    mesh.attributes['.sculpt_mask_band'].data.foreach_get('value', mask_data)\n"
        "result = {\n"
        "    'positions': hashlib.sha256(np.ascontiguousarray(coords).tobytes()).hexdigest(),\n"
        "    'base': hashlib.sha256(np.ascontiguousarray(base_data).tobytes()).hexdigest(),\n"
        "    'mask': hashlib.sha256(np.ascontiguousarray(mask_data).tobytes()).hexdigest(),\n"
        "    'attributes': sorted(attr.name for attr in mesh.attributes),\n"
        "    'diagnostics': sorted(\n"
        "        mat.name for mat in blinder.data.materials if mat.name.startswith('__blinder_diag_')\n"
        "    ),\n"
        "    'diag_objects': sorted(\n"
        "        obj.name for obj in blinder.data.objects if obj.name.startswith('__blinder_diag')\n"
        "    ),\n"
        "    'filter_size': float(blinder.context.scene.render.filter_size),\n"
        "    'hide_render': bool(blinder.data.objects['Heat'].hide_render),\n"
        "}\n"
    )


def _same(before: dict[str, Any], after: dict[str, Any]) -> None:
    assert after == before, {"before": before, "after": after}
    assert ".sculpt_heatmap_disp" not in after["attributes"], after["attributes"]
    assert ".sculpt_mask_band" in after["attributes"]
    assert ".sculpt_base" in after["attributes"]
    assert after["diagnostics"] == []
    assert after["diag_objects"] == []


def _ends(client: McpClient, path: str) -> dict[str, Any]:
    return client.python(
        "import numpy as np\n"
        "import blinder\n"
        "img = blinder.data.images.load(%r, check_existing=False)\n"
        "img.colorspace_settings.name = 'Non-Color'\n"
        "img.colorspace_settings.is_data = True\n"
        "width, height = int(img.size[0]), int(img.size[1])\n"
        "buf = np.empty(width * height * 4, dtype=np.float32)\n"
        "img.pixels.foreach_get(buf)\n"
        "blinder.data.images.remove(img)\n"
        "rgba = buf.reshape(height, width, 4)\n"
        "row = rgba[height // 2]\n"
        "opaque = np.flatnonzero(row[:, 3] >= (250.0 / 255.0))\n"
        "inset = max(4, int(len(opaque) // 10)) if len(opaque) else 0\n"
        "def levels(pixel):\n"
        "    return [int(round(float(channel) * 255.0)) for channel in pixel[:3]]\n"
        "left = levels(row[int(opaque[inset])]) if len(opaque) > inset * 2 else None\n"
        "right = levels(row[int(opaque[-1 - inset])]) if len(opaque) > inset * 2 else None\n"
        "result = {\n"
        "    'width': width,\n"
        "    'height': height,\n"
        "    'opaque': int(len(opaque)),\n"
        "    'left': left,\n"
        "    'right': right,\n"
        "}\n" % path
    )


def _palette_ends(pixels: dict[str, Any]) -> None:
    assert pixels["width"] == WIDTH and pixels["height"] == HEIGHT, pixels
    assert pixels["opaque"] >= 16, pixels
    assert pixels["left"] is not None and pixels["right"] is not None, pixels
    ends = sorted((pixels["left"], pixels["right"]), key=sum)
    assert _near(ends[0], (0, 0, 0)), pixels
    assert _near(ends[1], (255, 255, 255)), pixels


def _render_item(path: str, mode: str, **extra: Any) -> dict[str, Any]:
    item = {
        "mode": mode,
        "path": path,
        "w": WIDTH,
        "h": HEIGHT,
        "attribute_palette": "gray",
    }
    item.update(extra)
    return item


def _body(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": payload["ok"],
        "object": payload["object"],
        "masks": payload["masks"],
        "face_sets": payload["face_sets"],
    }


def run(binary: str) -> None:
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = {item["name"]: item for item in client.call("tools/list")["result"]["tools"]}
        sculpt = tools["blinder_sculpt"]
        mask_tool = tools["blinder_sculpt_mask"]
        assert sculpt["inputSchema"]["required"] == ["object", "ops"]
        assert mask_tool["inputSchema"]["required"] == ["object", "action"]
        assert "renders" in sculpt["inputSchema"]["properties"]
        assert "renders" in mask_tool["inputSchema"]["properties"]
        assert "renders" not in sculpt["inputSchema"]["required"]
        assert "renders" not in mask_tool["inputSchema"]["required"]
        for text in (sculpt["description"], mask_tool["description"]):
            assert "heatmap_disp" in text
            assert "mask:<name>" in text
            assert "attribute" in text
        modes = client.python(
            "from blinder.render_modes import RENDER_MODES\n"
            "result = list(RENDER_MODES)\n"
        )
        assert "attribute" in modes
        assert "heatmap_disp" not in modes
        assert not any(str(mode).startswith("mask:") for mode in modes)
        with tempfile.TemporaryDirectory(prefix="sculpt-heatmap-") as tmp:
            _prove(client, tmp)
    finally:
        client.close()


def _prove(client: McpClient, tmp: str) -> None:
    setup = client.python(
        "import hashlib\n"
        "import json\n"
        "import numpy as np\n"
        "import blinder\n"
        "blinder.clear_scene()\n"
        "obj = blinder.create_grid('Heat', x_segments=24, y_segments=4, size=1.0, calc_uvs=False)\n"
        "mesh = obj.data\n"
        "count = len(mesh.vertices)\n"
        "coords = np.empty((count, 3), dtype=np.float64)\n"
        "mesh.vertices.foreach_get('co', coords.ravel())\n"
        "xs = coords[:, 0]\n"
        "span = float(xs.max() - xs.min())\n"
        "t = (xs - float(xs.min())) / span\n"
        "flat = 0.4\n"
        "ramp = np.clip((t - flat) / (1.0 - 2.0 * flat), 0.0, 1.0)\n"
        "coords[:, 2] = ramp * 0.01\n"
        "base = coords.copy()\n"
        "base[:, 2] = 0.0\n"
        "mesh.vertices.foreach_set('co', np.ascontiguousarray(coords, dtype=np.float32).ravel())\n"
        "base_attr = mesh.attributes.new('.sculpt_base', 'FLOAT_VECTOR', 'POINT')\n"
        "base_attr.data.foreach_set('vector', np.ascontiguousarray(base, dtype=np.float32).ravel())\n"
        "mask = np.where(t <= flat, 0.0, np.where(t >= 1.0 - flat, 1.0, ramp)).astype(np.float32)\n"
        "mask_attr = mesh.attributes.new('.sculpt_mask_band', 'FLOAT', 'POINT')\n"
        "mask_attr.data.foreach_set('value', np.ascontiguousarray(mask))\n"
        "mesh['blinder_sculpt_masks'] = json.dumps({'order': ['band']}, separators=(',', ':'))\n"
        "mesh.update()\n"
        "stored = np.empty(count * 3, dtype=np.float32)\n"
        "mesh.vertices.foreach_get('co', stored)\n"
        "result = {\n"
        "    'vertices': count,\n"
        "    'z_min': float(stored[2::3].min()),\n"
        "    'z_max': float(stored[2::3].max()),\n"
        "    'mask_min': float(mask.min()),\n"
        "    'mask_max': float(mask.max()),\n"
        "}\n"
    )
    assert setup["vertices"] > 16, setup
    assert setup["z_min"] == 0.0, setup
    assert abs(setup["z_max"] - 0.01) < 1e-6, setup
    assert setup["mask_min"] == 0.0 and setup["mask_max"] == 1.0, setup
    before = _state(client)
    # cpu keeps the zero-strength smooth off the accelerator. strength 0 does not move vertices.
    zero = {
        "object": "Heat",
        "ops": [{"op": "smooth", "strength": 0}],
        "checkpoint": False,
        "device": "cpu",
    }

    plain = client.tool("blinder_sculpt", zero)
    assert plain["ok"] is True, plain
    assert "renders" not in plain, plain
    _same(before, _state(client))

    clay_path = os.path.join(tmp, "clay.png")
    clay = client.tool(
        "blinder_sculpt",
        {**zero, "renders": [{"mode": "clay", "path": clay_path, "w": 16, "h": 16}]},
    )
    assert clay["ok"] is False and clay["error"]["code"] == "INVALID_PARAM", clay
    assert "heatmap_disp" in clay["error"]["message"], clay
    assert "mask:<name>" in clay["error"]["message"], clay
    assert not os.path.exists(clay_path)
    _same(before, _state(client))

    missing_path = os.path.join(tmp, "missing.png")
    missing = client.tool(
        "blinder_sculpt_mask",
        {
            "object": "Heat",
            "action": "inspect",
            "name": "band",
            "renders": [{"mode": "mask:absent", "path": missing_path, "w": 16, "h": 16}],
        },
    )
    assert missing["ok"] is False and missing["error"]["code"] == "INVALID_PARAM", missing
    assert "absent" in missing["error"]["message"], missing
    assert "band" in missing["error"]["message"], missing
    assert not os.path.exists(missing_path)
    _same(before, _state(client))

    inspected = client.tool("blinder_sculpt_mask", {"object": "Heat", "action": "inspect", "name": "band"})
    assert inspected["ok"] is True, inspected
    assert "renders" not in inspected, inspected
    assert inspected["masks"][0]["name"] == "band"
    _same(before, _state(client))

    heat_path = os.path.join(tmp, "heat.png")
    heated = client.tool(
        "blinder_sculpt",
        {
            **zero,
            "renders": [
                _render_item(heat_path, "heatmap_disp", attribute_range=[0, 0.01]),
            ],
        },
    )
    assert heated["ok"] is True, heated
    assert len(heated["renders"]) == 1, heated
    heat = heated["renders"][0]
    assert set(heat) == {"mode", "path", "w", "h"}, heat
    assert heat["mode"] == "heatmap_disp"
    assert heat["w"] == WIDTH and heat["h"] == HEIGHT
    assert os.path.isfile(heat["path"]), heat
    _palette_ends(_ends(client, heat["path"]))
    _same(before, _state(client))
    print("[PASS] sculpt heatmap_disp gray ends within 2")

    mask_path = os.path.join(tmp, "mask.png")
    painted = client.tool(
        "blinder_sculpt_mask",
        {
            "object": "Heat",
            "action": "inspect",
            "name": "band",
            "renders": [
                _render_item(mask_path, "mask:band", attribute_range=[0, 1]),
            ],
        },
    )
    assert painted["ok"] is True, painted
    assert _body(painted) == _body(inspected), painted
    assert len(painted["renders"]) == 1, painted
    drawn = painted["renders"][0]
    assert set(drawn) == {"mode", "path", "w", "h"}, drawn
    assert drawn["mode"] == "mask:band"
    assert drawn["w"] == WIDTH and drawn["h"] == HEIGHT
    assert os.path.isfile(drawn["path"]), drawn
    _palette_ends(_ends(client, drawn["path"]))
    _same(before, _state(client))
    print("[PASS] sculpt mask render gray ends within 2")

    scaled_path = os.path.join(tmp, "mask_scaled.png")
    client.python(
        "import numpy as np\n"
        "import blinder\n"
        "mesh = blinder.data.objects['Heat'].data\n"
        "attr = mesh.attributes['.sculpt_mask_band']\n"
        "count = len(attr.data)\n"
        "values = np.empty(count, dtype=np.float32)\n"
        "attr.data.foreach_get('value', values)\n"
        "kept = mesh.attributes.new('.sculpt_mask_band_saved', 'FLOAT', 'POINT')\n"
        "kept.data.foreach_set('value', np.ascontiguousarray(values))\n"
        "attr.data.foreach_set('value', np.ascontiguousarray(values * np.float32(0.35)))\n"
        "mesh.update()\n"
        "result = {'max': float((values * np.float32(0.35)).max())}\n"
    )
    scaled = client.tool(
        "blinder_sculpt_mask",
        {
            "object": "Heat",
            "action": "inspect",
            "name": "band",
            "renders": [_render_item(scaled_path, "mask:band")],
        },
    )
    assert scaled["ok"] is True, scaled
    _palette_ends(_ends(client, scaled["renders"][0]["path"]))
    client.python(
        "import numpy as np\n"
        "import blinder\n"
        "mesh = blinder.data.objects['Heat'].data\n"
        "saved = mesh.attributes['.sculpt_mask_band_saved']\n"
        "count = len(saved.data)\n"
        "values = np.empty(count, dtype=np.float32)\n"
        "saved.data.foreach_get('value', values)\n"
        "mesh.attributes['.sculpt_mask_band'].data.foreach_set('value', np.ascontiguousarray(values))\n"
        "mesh.attributes.remove(saved)\n"
        "mesh.update()\n"
        "result = {'max': float(values.max())}\n"
    )
    _same(before, _state(client))
    print("[PASS] sculpt mask render normalizes a 0.35 peak")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: sculpt_heatmap_test.py <blinder>")
    run(sys.argv[1])
