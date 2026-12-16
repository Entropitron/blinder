#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for blinder_sculpt_brush and the stroke, clay, crease, and pinch ops.

The straight-stroke proof uses one alpha stamp. Stamp UVs are

    u = 0.5 + dot(p - center, tangent) / (2R)
    v = 0.5 + dot(p - center, bitangent) / (2R)

with tangent +X, bitangent +Y, and the stamp at the path midpoint. The alpha
is bilinear, row 0 at v = 0. A constant falloff is 1 inside the disk, so clay
on a flat grid moves z by amount_m times that sample.
"""

from __future__ import annotations

import json
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path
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


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def write_alpha(path: Path, size: int) -> None:
    """8-bit gray PNG. The value is bilinear in u and v, quantized to 8 bit."""
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        v = y / (size - 1)
        for x in range(size):
            u = x / (size - 1)
            value = 0.15 + 0.55 * u + 0.25 * v * (1.0 - u)
            raw.append(int(round(max(0.0, min(1.0, value)) * 255.0)))
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 0, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _png_chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", data[:8]
    assert data[12:16] == b"IHDR"
    return struct.unpack(">II", data[16:24])


def _coords(client: McpClient, name: str) -> list[list[float]]:
    return client.python(
        "import numpy as np\n"
        "import blinder\n"
        f"obj = blinder.data.objects[{name!r}]\n"
        "count = len(obj.data.vertices)\n"
        "raw = np.empty((count, 3), dtype=np.float32)\n"
        "obj.data.vertices.foreach_get('co', raw.ravel())\n"
        "result = raw.astype(np.float64).tolist()\n"
    )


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


def profile_code(name: str, alpha: str, radius: float, amount: float) -> str:
    return f"""
import struct
import zlib
import numpy as np
import blinder

def load_gray(path):
    data = open(path, "rb").read()
    if data[:8] != b"\\x89PNG\\r\\n\\x1a\\n":
        raise AssertionError("alpha is not a PNG")
    pos = 8
    width = height = None
    idat = b""
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        tag = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, bit, color, comp, _filt, inter = struct.unpack(">IIBBBBB", chunk)
            if (bit, color, comp, inter) != (8, 0, 0, 0):
                raise AssertionError((bit, color, comp, inter))
        elif tag == b"IDAT":
            idat += chunk
        elif tag == b"IEND":
            break
    raw = zlib.decompress(idat)
    stride = width
    rows = []
    cursor = 0
    for _ in range(height):
        if raw[cursor] != 0:
            raise AssertionError("expected filter 0")
        cursor += 1
        rows.append(raw[cursor:cursor + stride])
        cursor += stride
    image = np.frombuffer(b"".join(rows), dtype=np.uint8).reshape(height, width).astype(np.float64) / 255.0
    return image

def sample(image, u, v):
    height, width = image.shape
    x = np.clip(u, 0.0, 1.0) * (width - 1)
    y = np.clip(v, 0.0, 1.0) * (height - 1)
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    x1 = np.minimum(x0 + 1, width - 1)
    y1 = np.minimum(y0 + 1, height - 1)
    tx = x - x0
    ty = y - y0
    return (
        image[y0, x0] * (1.0 - tx) * (1.0 - ty)
        + image[y0, x1] * tx * (1.0 - ty)
        + image[y1, x0] * (1.0 - tx) * ty
        + image[y1, x1] * tx * ty
    )

obj = blinder.data.objects[{name!r}]
count = len(obj.data.vertices)
coords32 = np.empty((count, 3), dtype=np.float32)
obj.data.vertices.foreach_get("co", coords32.ravel())
coords = coords32.astype(np.float64)
radius = {radius!r}
amount = {amount!r}
# One stamp at the origin. Tangent is +X and bitangent is +Y.
u = 0.5 + coords[:, 0] / (2.0 * radius)
v = 0.5 + coords[:, 1] / (2.0 * radius)
radial = np.hypot(coords[:, 0], coords[:, 1])
inside = radial <= 0.90 * radius
outside = radial >= 1.05 * radius
alpha = sample(load_gray({alpha!r}), u, v)
error = np.abs(coords[inside, 2] - amount * alpha[inside])
result = {{
    "max_abs": float(error.max()) if error.size else -1.0,
    "limit": 0.03 * amount,
    "inside": int(inside.sum()),
    "outside_max_abs_z": float(np.max(np.abs(coords[outside, 2]))) if np.any(outside) else 0.0,
    "mean_inside_z": float(coords[inside, 2].mean()) if np.any(inside) else 0.0,
}}
"""


def run(binary: str) -> None:
    client = McpClient(binary)
    folder = Path(tempfile.mkdtemp(prefix="sculpt-brush-"))
    alpha = folder / "alpha.png"
    preview = folder / "preview.png"
    write_alpha(alpha, 33)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = client.call("tools/list")["result"]["tools"]
        listed = next(item for item in tools if item["name"] == "blinder_sculpt_brush")
        text = listed["description"]
        for phrase in ("define", "list", "preview", "alpha", "falloff", "metres"):
            assert phrase in text, phrase
        schema = listed["inputSchema"]
        assert schema["additionalProperties"] is False
        assert schema["required"] == ["action", "directory"]
        assert set(schema["properties"]) >= {"action", "directory", "name", "brush", "filepath"}
        sculpt = next(item for item in tools if item["name"] == "blinder_sculpt")
        for phrase in (
            "stroke",
            "clay",
            "crease",
            "pinch",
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
        ):
            assert phrase in sculpt["description"], phrase

        client.python(
            "import blinder\n"
            "blinder.clear_scene()\n"
            "blinder.create_grid('Stamp', x_segments=48, y_segments=48, size=2.0, calc_uvs=False)\n"
            "blinder.create_grid('Strip', x_segments=40, y_segments=40, size=2.0, calc_uvs=False)\n"
            "blinder.create_grid('Crease', x_segments=40, y_segments=40, size=2.0, calc_uvs=False)\n"
            "blinder.create_grid('Pinch', x_segments=40, y_segments=40, size=2.0, calc_uvs=False)\n"
        )
        before = digest(client, "Stamp")

        defined = client.tool(
            "blinder_sculpt_brush",
            {
                "action": "define",
                "directory": str(folder),
                "name": "ridge",
                "brush": {
                    "base": {"op": "clay", "amount_m": 0.02, "plane": "local_avg", "accumulate": False},
                    "falloff": {"curve": "constant", "hardness": 0},
                    "alpha": {"image": str(alpha)},
                    "mapping": {"mode": "stamp"},
                    "noise": {"kind": "value", "amplitude_m": 0, "scale_m": 0.05, "seed": 0},
                },
            },
        )
        assert defined["ok"] is True and defined["action"] == "define", defined
        assert defined["name"] == "ridge"
        assert Path(defined["path"]).is_file()
        stored = json.loads(Path(defined["path"]).read_text(encoding="utf-8"))
        for key in ("base", "falloff", "alpha", "mapping", "noise"):
            assert key in stored, stored

        listed_brushes = client.tool(
            "blinder_sculpt_brush",
            {"action": "list", "directory": str(folder)},
        )
        assert listed_brushes["ok"] is True, listed_brushes
        assert listed_brushes["names"] == ["ridge"], listed_brushes

        drawn = client.tool(
            "blinder_sculpt_brush",
            {
                "action": "preview",
                "directory": str(folder),
                "name": "ridge",
                "filepath": str(preview),
            },
        )
        assert drawn["ok"] is True, drawn
        assert preview.is_file() and preview.stat().st_size > 32
        width, height = png_size(preview)
        assert (width, height) == (drawn["width"], drawn["height"]) == (128, 128)
        assert digest(client, "Stamp") == before

        missing = client.tool(
            "blinder_sculpt",
            {
                "object": "Stamp",
                "device": "cpu",
                "checkpoint": False,
                "ops": [{
                    "op": "stroke",
                    "brush": "no-such-brush",
                    "directory": str(folder),
                    "path": [[-0.2, 0.0, 0.0], [0.2, 0.0, 0.0]],
                    "radius_m": 0.55,
                    "spacing": 1,
                }],
            },
        )
        assert missing["ok"] is False and missing["error"]["code"] == "INVALID_PARAM", missing
        assert "ridge" in missing["error"]["message"], missing
        assert missing["error"]["details"]["available"] == ["ridge"], missing
        assert digest(client, "Stamp") == before

        unknown = client.tool(
            "blinder_sculpt",
            {
                "object": "Stamp",
                "device": "cpu",
                "checkpoint": False,
                "ops": [{
                    "op": "stroke",
                    "brush": "ridge",
                    "directory": str(folder),
                    "path": [[-0.2, 0.0, 0.0], [0.2, 0.0, 0.0]],
                    "radius_m": 0.55,
                    "nope": 1,
                }],
            },
        )
        assert unknown["ok"] is False and unknown["error"]["code"] == "INVALID_PARAM", unknown
        assert "nope" in unknown["error"]["message"], unknown
        assert "brush" in unknown["error"]["details"]["valid_keys"], unknown
        assert "directory" in unknown["error"]["details"]["valid_keys"], unknown
        assert "path" in unknown["error"]["details"]["valid_keys"], unknown
        assert digest(client, "Stamp") == before

        amount = 0.02
        radius = 0.55
        stroked = client.tool(
            "blinder_sculpt",
            {
                "object": "Stamp",
                "device": "cpu",
                "checkpoint": False,
                "ops": [{
                    "op": "stroke",
                    "brush": "ridge",
                    "directory": str(folder),
                    "path": [[-0.2, 0.0, 0.0], [0.2, 0.0, 0.0]],
                    "radius_m": radius,
                    "spacing": 1,
                }],
            },
        )
        assert stroked["ok"] is True and stroked["committed"] is True, stroked
        assert stroked["device"]["used"] == "cpu"
        assert stroked["per_op"][0]["op"] == "stroke"
        report = client.python(profile_code("Stamp", str(alpha), radius, amount))
        assert report["inside"] > 50, report
        assert report["max_abs"] <= report["limit"], report
        assert report["outside_max_abs_z"] <= 1e-6, report
        assert report["mean_inside_z"] > 0.0, report
        after = digest(client, "Stamp")
        assert after != before
        again = client.tool(
            "blinder_sculpt",
            {
                "object": "Stamp",
                "device": "cpu",
                "checkpoint": False,
                "ops": [{
                    "op": "stroke",
                    "brush": "absent",
                    "directory": str(folder),
                    "path": [[0.0, 0.0, 0.0]],
                    "radius_m": 0.2,
                }],
            },
        )
        assert again["ok"] is False and again["error"]["code"] == "INVALID_PARAM", again
        assert "ridge" in again["error"]["details"]["available"], again
        assert digest(client, "Stamp") == after

        strip = client.tool(
            "blinder_sculpt",
            {
                "object": "Strip",
                "device": "cpu",
                "checkpoint": False,
                "ops": [{
                    "op": "clay",
                    "amount_m": 0.01,
                    "path": [[-0.6, 0.0, 0.0], [0.6, 0.0, 0.0]],
                    "radius_m": 0.15,
                    "falloff": {"curve": "constant", "hardness": 0},
                }],
            },
        )
        assert strip["ok"] is True and strip["committed"] is True, strip
        strip_report = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "obj = blinder.data.objects['Strip']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float32)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "coords = coords.astype(np.float64)\n"
            "core = (np.abs(coords[:, 0]) <= 0.4) & (np.abs(coords[:, 1]) <= 0.08)\n"
            "far = (np.abs(coords[:, 0]) <= 0.4) & (np.abs(coords[:, 1]) >= 0.25)\n"
            "result = {\n"
            "    'core': int(core.sum()),\n"
            "    'core_z': float(np.max(np.abs(coords[core, 2] - 0.01))) if np.any(core) else -1.0,\n"
            "    'far_z': float(np.max(np.abs(coords[far, 2]))) if np.any(far) else -1.0,\n"
            "}\n"
        )
        assert strip_report["core"] > 10, strip_report
        assert strip_report["core_z"] <= 1e-5, strip_report
        assert strip_report["far_z"] <= 1e-6, strip_report

        crease = client.tool(
            "blinder_sculpt",
            {
                "object": "Crease",
                "device": "cpu",
                "checkpoint": False,
                "ops": [{
                    "op": "crease",
                    "path": [[-0.5, 0.0, 0.0], [0.5, 0.0, 0.0]],
                    "radius_m": 0.2,
                    "depth_m": -0.01,
                    "pinch": 0,
                    "profile": "v",
                }],
            },
        )
        assert crease["ok"] is True, crease
        crease_report = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "obj = blinder.data.objects['Crease']\n"
            "count = len(obj.data.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float32)\n"
            "obj.data.vertices.foreach_get('co', coords.ravel())\n"
            "coords = coords.astype(np.float64)\n"
            "line = (np.abs(coords[:, 0]) <= 0.3) & (np.abs(coords[:, 1]) <= 1e-6)\n"
            "result = {\n"
            "    'line': int(line.sum()),\n"
            "    'z': float(np.max(np.abs(coords[line, 2] + 0.01))) if np.any(line) else -1.0,\n"
            "}\n"
        )
        assert crease_report["line"] > 0, crease_report
        assert crease_report["z"] <= 1e-5, crease_report

        pinch_before = _coords(client, "Pinch")
        pinch = client.tool(
            "blinder_sculpt",
            {
                "object": "Pinch",
                "device": "cpu",
                "checkpoint": False,
                "ops": [{
                    "op": "pinch",
                    "path": [[-0.5, 0.0, 0.0], [0.5, 0.0, 0.0]],
                    "radius_m": 0.2,
                    "pinch": 1,
                    "depth_m": 0,
                    "profile": "v",
                }],
            },
        )
        assert pinch["ok"] is True, pinch
        pinch_after = _coords(client, "Pinch")
        pinched = 0
        for before, after in zip(pinch_before, pinch_after):
            x0, y0, z0 = before
            x1, y1, z1 = after
            if abs(x0) <= 0.3 and 1e-6 < abs(y0) < 0.2:
                # profile v and pinch 1: new y = y * (|y| / radius).
                expected = y0 * (abs(y0) / 0.2)
                assert abs(y1 - expected) <= 1e-5, (before, after, expected)
                assert abs(x1 - x0) <= 1e-6 and abs(z1 - z0) <= 1e-6
                pinched += 1
        assert pinched > 0, pinched

        print(
            f"sculpt_brush profile_max_m {report['max_abs']:.8f}"
            f" limit_m {report['limit']:.8f}"
            f" inside {report['inside']}"
            f" preview {width}x{height}"
        )
    finally:
        client.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: sculpt_brush_test.py <blinder>")
    run(sys.argv[1])
