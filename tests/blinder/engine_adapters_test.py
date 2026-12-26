#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Syntax-check first-party engine adapters and read runtime IDs from a GLB."""

from __future__ import annotations

import ast
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / "scripts" / "blinder_agent_kit"


def pack_glb(document: dict) -> bytes:
    payload = json.dumps(document, separators=(",", ":")).encode("utf-8")
    payload += b" " * ((4 - (len(payload) % 4)) % 4)
    body = struct.pack("<II", len(payload), 0x4E4F534A) + payload
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def main() -> int:
    ast.parse((KIT / "unreal_import.py").read_text(encoding="utf-8"))
    csharp = (KIT / "unity" / "BlinderGltfLoader.cs").read_text(encoding="utf-8")
    assert "ReadRuntime" in csharp and "blinder_runtime" in csharp
    subprocess.run(["node", "--check", str(KIT / "three_loader.mjs")], check=True)
    subprocess.run(["node", "--check", str(KIT / "babylon_loader.mjs")], check=True)

    document = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0], "extras": {"blinder_runtime": {"id": "scene_main", "components": {"game:event": {"action": "open"}}}}}],
        "nodes": [{"name": "Lid", "extras": {"blinder_runtime": {"id": "node_lid", "components": {}}}}],
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "asset.glb"
        path.write_bytes(pack_glb(document))
        sys.path.insert(0, str(KIT))
        import unreal_import

        runtime = unreal_import.read_runtime(str(path))
        assert runtime["scene"]["id"] == "scene_main", runtime
        assert runtime["nodes"][0]["id"] == "node_lid", runtime
        script = (
            "import { readRuntimeFromJson } from "
            + json.dumps((KIT / "three_loader.mjs").as_uri())
            + ";\n"
            "const runtime = readRuntimeFromJson("
            + json.dumps(document)
            + ");\n"
            "if (runtime.scene.id !== 'scene_main') throw new Error('missing scene id');\n"
            "if (runtime.nodes[0].id !== 'node_lid') throw new Error('missing node id');\n"
        )
        subprocess.run(["node", "--input-type=module", "-e", script], check=True)
        babylon = (
            "import { readRuntimeFromJson } from "
            + json.dumps((KIT / "babylon_loader.mjs").as_uri())
            + ";\n"
            "const runtime = readRuntimeFromJson("
            + json.dumps(document)
            + ");\n"
            "if (runtime.scene.id !== 'scene_main') throw new Error('missing scene id');\n"
        )
        subprocess.run(["node", "--input-type=module", "-e", babylon], check=True)
    print("engine_adapters ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
