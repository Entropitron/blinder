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
        names = {tool["name"] for tool in client.call("tools/list")["result"]["tools"]}
        assert "blinder_make_texture" in names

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
        print("[PASS] test_make_texture: noise and voronoi tile, and the seed repeats")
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
