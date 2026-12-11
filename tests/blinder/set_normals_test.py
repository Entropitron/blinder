#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""blinder_set_normals: by-angle shading splits a cube in GLB; smooth shading does not.

Usage:
    python3 tests/blinder/set_normals_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import struct
import subprocess
import tempfile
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


def glb_position_count(path: str) -> int:
    raw = open(path, "rb").read()
    if len(raw) < 20 or raw[:4] != b"glTF":
        raise AssertionError(f"{path} is not a GLB ({len(raw)} bytes)")
    offset = 12
    doc = None
    while offset + 8 <= len(raw):
        chunk_len, chunk_type = struct.unpack_from("<II", raw, offset)
        chunk = raw[offset + 8 : offset + 8 + chunk_len]
        offset += 8 + chunk_len
        if chunk_type == 0x4E4F534A:
            doc = json.loads(chunk)
            break
    if doc is None:
        raise AssertionError(f"{path} has no JSON chunk")
    total = 0
    for mesh in doc["meshes"]:
        for prim in mesh["primitives"]:
            accessor = doc["accessors"][prim["attributes"]["POSITION"]]
            total += int(accessor["count"])
    return total


def test_set_normals_cube(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    tmp = tempfile.mkdtemp(prefix="blinder_set_normals_")
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "set-normals", "version": "1.0"},
            },
        )
        assert "result" in init, init
        client.notify("notifications/initialized")
        names = {tool["name"] for tool in client.call("tools/list")["result"]["tools"]}
        assert "blinder_set_normals" in names
        schema = next(tool for tool in client.call("tools/list")["result"]["tools"] if tool["name"] == "blinder_set_normals")
        assert schema["inputSchema"]["properties"]["mode"]["enum"] == ["smooth", "flat", "angle"]

        made = client.tool(
            "blinder_run_python",
            {
                "code": (
                    "obj = blinder.create_cube('Box', size=2.0, calc_uvs=False)\n"
                    "while obj.data.uv_layers:\n"
                    "    obj.data.uv_layers.remove(obj.data.uv_layers[0])\n"
                    "result = len(obj.data.vertices)\n"
                )
            },
        )
        assert made["ok"] is True and made["result"] == 8, made

        missing = client.tool("blinder_set_normals", {"name": "Box", "mode": "angle"}, expect_error=True)
        assert "angle_deg" in missing["error"], missing

        angled = client.tool("blinder_set_normals", {"name": "Box", "mode": "angle", "angle_deg": 30})
        assert angled["mode"] == "angle" and angled["angle_deg"] == 30.0, angled
        assert angled["sharp_edges"] == 12, angled
        angle_path = f"{tmp}/angle.glb"
        client.tool(
            "blinder_export_asset",
            {"filepath": angle_path, "profile": "gltf_glb", "targets": ["Box"], "qa_enabled": False, "auto_uv": False},
        )
        assert glb_position_count(angle_path) == 24, glb_position_count(angle_path)

        smooth = client.tool("blinder_set_normals", {"name": "Box", "mode": "smooth"})
        assert smooth["mode"] == "smooth" and smooth["sharp_edges"] == 0, smooth
        smooth_path = f"{tmp}/smooth.glb"
        client.tool(
            "blinder_export_asset",
            {"filepath": smooth_path, "profile": "gltf_glb", "targets": ["Box"], "qa_enabled": False, "auto_uv": False},
        )
        assert glb_position_count(smooth_path) == 8, glb_position_count(smooth_path)
        print("[PASS] test_set_normals_cube: angle 30 -> 24 GLB verts, smooth -> 8")
    finally:
        client.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    test_set_normals_cube(args.blinder)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
