#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A fracture that times out must not leave the pieces it already made.

    python3 tests/blinder/fracture_cleanup_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "300"],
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

    def tool_raw(self, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        response = self.call("tools/call", {"name": name, "arguments": arguments})
        assert "result" in response, response
        result = response["result"]
        payload = json.loads(result["content"][0]["text"])
        return bool(result["isError"]), payload

    def close(self) -> None:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)


CUBE = """
import blinder
blinder.ops.wm.read_factory_settings(use_empty=True)
verts = [(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]
faces = [(0,1,2,3),(4,7,6,5),(0,4,5,1),(1,5,6,2),(2,6,7,3),(3,7,4,0)]
mesh = blinder.data.meshes.new("Cube")
mesh.from_pydata(verts, [], faces)
obj = blinder.data.objects.new("Cube", mesh)
blinder.context.scene.collection.objects.link(obj)
result = True
"""


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: fracture_cleanup_test.py /path/to/blinder", file=sys.stderr)
        return 1
    client = McpClient(sys.argv[1])
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        made = client.tool_raw("blinder_run_python", {"code": CUBE, "timeout_s": 30})
        assert made[0] is False, made
        timed = client.tool_raw(
            "blinder_fracture",
            {"name": "Cube", "count": 1000, "seed": 1, "timeout_s": 2},
        )
        assert timed[0] is True, timed
        assert "timed out" in json.dumps(timed[1]).lower(), timed
        left = client.tool_raw(
            "blinder_run_python",
            {
                "code": (
                    "import blinder\n"
                    "result = sorted(obj.name for obj in blinder.data.objects if 'fracture' in obj.name or obj.name.startswith('_blinder_fracture'))\n"
                ),
                "timeout_s": 30,
            },
        )
        assert left[0] is False, left
        names = left[1]["result"]
        assert names == [], names
    finally:
        client.close()
    print("fracture_cleanup_test: timed-out fracture left no pieces")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
