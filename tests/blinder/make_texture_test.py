#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""blinder_make_texture writes a tileable, seed-stable PNG.

Usage:
    python3 tests/blinder/make_texture_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import struct
import subprocess
import tempfile
import zlib
from typing import Any


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "120"],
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


def png_header(path: str) -> tuple[int, int, int, int]:
    data = open(path, "rb").read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError(f"{path} is not a PNG")
    length = struct.unpack(">I", data[8:12])[0]
    assert data[12:16] == b"IHDR"
    width, height, bit, color, _comp, _filt, _inter = struct.unpack(">IIBBBBB", data[16 : 16 + length])
    return width, height, bit, color


def read_rgb_png(path: str) -> tuple[int, int, list[bytes]]:
    data = open(path, "rb").read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError(f"{path} is not a PNG")
    pos = 8
    width = height = None
    idat = b""
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        tag = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, bit, color, comp, filt, inter = struct.unpack(">IIBBBBB", chunk)
            assert (bit, color, comp, filt, inter) == (8, 2, 0, 0, 0), (bit, color, comp, filt, inter)
        elif tag == b"IDAT":
            idat += chunk
        elif tag == b"IEND":
            break
    assert width and height
    raw = zlib.decompress(idat)
    stride = width * 3
    rows: list[bytes] = []
    cursor = 0
    for _ in range(height):
        assert raw[cursor] == 0, "unexpected PNG filter"
        cursor += 1
        rows.append(raw[cursor : cursor + stride])
        cursor += stride
    return width, height, rows


def assert_tiles(path: str, size: int) -> None:
    width, height, rows = read_rgb_png(path)
    assert (width, height) == (size, size), (width, height)
    assert rows[0] == rows[-1], "top and bottom edges differ"
    for row in rows:
        assert row[:3] == row[-3:], "left and right edges differ"


def test_make_texture(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    tmp = tempfile.mkdtemp(prefix="blinder_make_texture_")
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "make-texture", "version": "1.0"},
            },
        )
        assert "result" in init, init
        client.notify("notifications/initialized")
        tools = client.call("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in tools}
        assert "blinder_make_texture" in names and "blinder_process_texture" in names
        make_schema = next(tool for tool in tools if tool["name"] == "blinder_make_texture")
        assert "crystal" in make_schema["inputSchema"]["properties"]["kind"]["enum"]
        process_schema = next(tool for tool in tools if tool["name"] == "blinder_process_texture")
        assert process_schema["inputSchema"]["properties"]["action"]["enum"] == [
            "height_to_normal",
            "levels",
            "orm",
            "seamless",
            "resize",
        ]

        size = 48
        common = {"size": size, "cells": 8, "minimum": 0.25, "maximum": 0.75}
        noise_a = f"{tmp}/noise-a.png"
        noise_b = f"{tmp}/noise-b.png"
        noise_c = f"{tmp}/noise-c.png"
        voronoi_a = f"{tmp}/voronoi-a.png"
        made = client.tool("blinder_make_texture", {"filepath": noise_a, "kind": "noise", "seed": 7, **common})
        assert made["seed"] == 7 and made["path"].endswith("noise-a.png"), made
        client.tool("blinder_make_texture", {"filepath": noise_b, "kind": "noise", "seed": 7, **common})
        client.tool("blinder_make_texture", {"filepath": noise_c, "kind": "noise", "seed": 8, **common})
        client.tool("blinder_make_texture", {"filepath": voronoi_a, "kind": "voronoi", "seed": 7, **common})

        assert open(noise_a, "rb").read() == open(noise_b, "rb").read(), "same seed changed the PNG"
        assert open(noise_a, "rb").read() != open(noise_c, "rb").read(), "different seeds matched"
        for path in (noise_a, voronoi_a):
            assert_tiles(path, size)
            _width, _height, rows = read_rgb_png(path)
            samples = [byte for row in rows for byte in row]
            assert min(samples) >= round(0.25 * 255) - 1, min(samples)
            assert max(samples) <= round(0.75 * 255) + 1, max(samples)
        for kind in ("fbm", "ridged", "crystal", "domain_warp", "bricks", "scratches"):
            path = f"{tmp}/{kind}.png"
            again = f"{tmp}/{kind}-again.png"
            made_kind = client.tool("blinder_make_texture", {"filepath": path, "kind": kind, "seed": 3, **common})
            assert made_kind["kind"] == kind, made_kind
            client.tool("blinder_make_texture", {"filepath": again, "kind": kind, "seed": 3, **common})
            assert open(path, "rb").read() == open(again, "rb").read(), kind
            assert_tiles(path, size)

        gray = f"{tmp}/gray16.png"
        gray_info = client.tool(
            "blinder_make_texture",
            {"filepath": gray, "kind": "fbm", "seed": 3, "grayscale": True, "depth": 16, **common},
        )
        assert gray_info["grayscale"] is True and gray_info["depth"] == 16, gray_info
        g_width, g_height, bit, color = png_header(gray)
        assert (g_width, g_height, bit, color) == (size, size, 16, 0), (g_width, g_height, bit, color)

        normal_path = f"{tmp}/normal.png"
        normal = client.tool(
            "blinder_process_texture",
            {"filepath": noise_a, "output": normal_path, "action": "height_to_normal", "strength": 4},
        )
        assert normal["channels"] == 3 and normal["action"] == "height_to_normal", normal
        assert_tiles(normal_path, size)
        _w, _h, normal_rows = read_rgb_png(normal_path)
        center = normal_rows[size // 2][(size // 2) * 3 : (size // 2) * 3 + 3]
        assert center[2] > 200, center

        level_path = f"{tmp}/levels.png"
        client.tool(
            "blinder_process_texture",
            {
                "filepath": noise_a,
                "output": level_path,
                "action": "levels",
                "in_min": 0,
                "in_max": 1,
                "out_min": 0,
                "out_max": 0.25,
            },
        )
        _w, _h, level_rows = read_rgb_png(level_path)
        assert max(byte for row in level_rows for byte in row) <= round(0.25 * 255) + 1

        orm_path = f"{tmp}/orm.png"
        orm = client.tool(
            "blinder_process_texture",
            {
                "output": orm_path,
                "action": "orm",
                "occlusion_value": 0.2,
                "roughness_value": 0.4,
                "metallic_value": 0.8,
                "width": 8,
                "height": 8,
            },
        )
        assert orm["channels"] == 3 and orm["width"] == 8, orm
        _w, _h, orm_rows = read_rgb_png(orm_path)
        pixel = orm_rows[0][:3]
        assert pixel[0] == round(0.2 * 255), pixel
        assert pixel[1] == round(0.4 * 255), pixel
        assert pixel[2] == round(0.8 * 255), pixel

        small_path = f"{tmp}/small.png"
        small = client.tool(
            "blinder_process_texture",
            {"filepath": noise_a, "output": small_path, "action": "resize", "width": 16, "height": 12},
        )
        assert (small["width"], small["height"]) == (16, 12), small

        seam_path = f"{tmp}/seam.png"
        client.tool(
            "blinder_process_texture",
            {"filepath": noise_a, "output": seam_path, "action": "seamless", "margin": 0.2},
        )
        assert_tiles(seam_path, size)
        print("[PASS] test_make_texture: procedural kinds tile, and process writes normal, ORM, and resize")
    finally:
        client.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    test_make_texture(args.blinder)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
