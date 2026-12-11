#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for baking procedural materials into portable image-backed PBR textures.

Usage:
    python3 tests/blinder/textures_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from typing import Any


MARKER = "BLINDER_TEX_JSON:"
PNG_SIGNATURE = b"\x89PNG"


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 600) -> tuple[subprocess.CompletedProcess[str], float]:
    start = time.monotonic()
    proc = subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)
    return proc, time.monotonic() - start


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 600) -> tuple[dict[str, Any], float]:
    tmp = tempfile.mkdtemp(prefix="blinder_tex_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(f"OUTDIR = {tmp!r}\n" + textwrap.dedent(source).lstrip("\n"))
        proc, elapsed = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}) in {elapsed:.3f}s:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout), elapsed
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "240"],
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

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, resp
        res = resp["result"]
        assert res.get("isError") is False, f"Tool {name} failed: {res['content'][0]['text']}"
        return json.loads(res["content"][0]["text"])

    def close(self) -> int:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        self.proc.wait(timeout=30)
        return int(self.proc.returncode or 0)

    def force_close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)


SCRIPT = r'''
import json
import logging
import os

import numpy as np

import blinder

MARKER = "BLINDER_TEX_JSON:"

def image_std(path):
    img = blinder.data.images.load(path, check_existing=False)
    try:
        width, height = int(img.size[0]), int(img.size[1])
        buf = np.empty(width * height * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        rgb = buf.reshape((height, width, 4))[:, :, :3]
        return float(rgb.std()), width, height
    finally:
        blinder.data.images.remove(img)

def role_map(report):
    found = {}
    for mat in report["materials"]:
        for tex in mat["textures"]:
            for role in tex["roles"]:
                found[role] = tex
    return found

class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.rows = []
    def emit(self, record):
        self.rows.append((record.levelname, record.getMessage()))

blinder.clear_scene()
wood = blinder.create_cube("WoodCube", size=1.0, calc_uvs=False)
metal = blinder.create_cylinder("MetalCyl", radius=0.4, depth=1.2, location=(2.5, 0.0, 0.6), calc_uvs=False)
blinder.create_material_preset("wood", "WoodMat", assign_to=wood)
blinder.create_material_preset("brushed_metal", "MetalMat", assign_to=metal)
before_wood = blinder.inspect_material_textures(wood)
before_metal = blinder.inspect_material_textures("MetalMat")
assert before_wood["portable"] is False and before_wood["procedural_nodes"] > 0, before_wood
assert before_metal["portable"] is False and before_metal["procedural_nodes"] > 0, before_metal
assert before_wood["image_count"] == 0

plain = blinder.create_cube("PlainCube", size=1.0, location=(-2.5, 0.0, 0.5))
blinder.assign_material(plain, blinder.create_pbr_material("FlatGray", base_color=(0.6, 0.6, 0.6), roughness=0.4))
plain_path = os.path.join(OUTDIR, "plain.glb")
plain_export = blinder.export_asset(plain_path, profile="gltf_glb", targets=[plain], qa_strict=True)

baked = blinder.bake_material_to_pbr(
    wood,
    os.path.join(OUTDIR, "wood"),
    resolution=128,
    samples=4,
    pack_orm=True,
    auto_uv=True,
    assign=True,
)
assert baked["assigned"] is True
assert baked["orm_packed"] is True
assert baked["original_material"] == "WoodMat"
assert baked["material"] == "WoodCube_BakedPBR"
assert blinder.data.materials.get("WoodMat") is not None
assert wood.data.materials[0].name == "WoodCube_BakedPBR"
assert len(wood.data.uv_layers) >= 1
for key in ("base_color", "roughness", "metallic", "normal", "ao"):
    assert os.path.isfile(baked["maps"][key]), baked["maps"]
assert os.path.isfile(baked["orm"])
assert baked["texture_bytes_total"] > 1000
base_std, width, height = image_std(baked["maps"]["base_color"])
assert width == 128 and height == 128
assert base_std > 0.01, base_std

after = blinder.inspect_material_textures(wood)
assert after["portable"] is True, after
assert after["procedural_nodes"] == 0
roles = role_map(after)
assert roles["base_color"]["colorspace"] == "sRGB"
assert roles["normal"]["colorspace"] == "Non-Color"
assert "roughness" in roles and "metallic" in roles and "ao" in roles
for role in ("roughness", "metallic", "ao", "normal"):
    assert roles[role]["colorspace"] == "Non-Color", roles[role]
    assert roles[role]["exists"] is True
    assert roles[role]["width"] == 128

handler = _Capture()
logging.getLogger("glTFImporter").addHandler(handler)
glb_path = os.path.join(OUTDIR, "wood.glb")
try:
    exported = blinder.export_asset(glb_path, profile="gltf_glb", targets=[wood], qa_strict=True)
finally:
    logging.getLogger("glTFImporter").removeHandler(handler)
warnings = [f"{level}: {msg}" for level, msg in handler.rows if level in ("WARNING", "ERROR", "CRITICAL")]
qa_warnings = [item for item in (exported.get("qa") or {}).get("findings", []) if item.get("severity") == "warning"]
with open(glb_path, "rb") as fh:
    glb = fh.read()
assert exported["size_bytes"] > plain_export["size_bytes"], (exported["size_bytes"], plain_export["size_bytes"])
assert PNG_SIGNATURE in glb

blinder.clear_scene()
scene_wood = blinder.create_cube("SceneWood", size=1.0, calc_uvs=False)
scene_metal = blinder.create_cylinder("SceneMetal", radius=0.35, depth=1.0, location=(1.8, 0.0, 0.5), segments=16, calc_uvs=False)
blinder.create_material_preset("wood", "SceneWoodMat", assign_to=scene_wood)
blinder.create_material_preset("brushed_metal", "SceneMetalMat", assign_to=scene_metal)
rig = blinder.create_cube("RigMesh", size=0.2, location=(0.0, 3.0, 0.0))
rig["blinder_lighting_rig"] = True
blinder.create_light("SkipLight", light_type="POINT", location=(0.0, -3.0, 2.0))
scene = blinder.bake_scene_materials(
    os.path.join(OUTDIR, "scene"),
    resolution=64,
    samples=1,
    pack_orm=True,
    assign=True,
    auto_uv=True,
)
names = {item["target"] for item in scene["results"]}
assert scene["baked_count"] == 2, scene
assert names == {"SceneWood", "SceneMetal"}
assert {"RigMesh", "SkipLight"} <= {item["name"] for item in scene["skipped"]}
for item in scene["results"]:
    assert os.path.isfile(item["maps"]["base_color"])
    assert os.path.isfile(item["orm"])
    assert item["orm_packed"] is True
metal_report = blinder.inspect_material_textures("SceneMetal")
assert metal_report["portable"] is True, metal_report

print(MARKER + json.dumps({
    "base_std": base_std,
    "texture_bytes_total": baked["texture_bytes_total"],
    "plain_bytes": plain_export["size_bytes"],
    "glb_bytes": exported["size_bytes"],
    "png_embedded": PNG_SIGNATURE in glb,
    "export_warnings": warnings,
    "qa_warnings": qa_warnings,
    "scene_baked": scene["baked_count"],
    "auto_uv": baked["auto_uv"],
}))
'''

# The script above references blinder and PNG_SIGNATURE. Inject imports the script expects.
SCRIPT = SCRIPT.replace("import blinder\n", "import blinder\nimport blinder\n", 1)
SCRIPT = SCRIPT.replace("assert PNG_SIGNATURE in glb", "assert b'\\x89PNG' in glb")
SCRIPT = SCRIPT.replace(
    '"png_embedded": PNG_SIGNATURE in glb,',
    '"png_embedded": b"\\x89PNG" in glb,',
)


def test_bake_portable_pbr_and_glb(blinder_bin: str) -> None:
    payload, elapsed = launch_script(blinder_bin, SCRIPT)
    assert payload["auto_uv"] is True
    assert payload["base_std"] > 0.01
    assert payload["png_embedded"] is True
    assert payload["glb_bytes"] > payload["plain_bytes"]
    assert payload["scene_baked"] == 2
    assert payload["export_warnings"] == [], payload["export_warnings"]
    assert payload["qa_warnings"] == [], payload["qa_warnings"]
    print(
        f"[PASS] test_bake_portable_pbr_and_glb ({elapsed:.3f}s): "
        f"wood std {payload['base_std']:.4f}, glb {payload['glb_bytes']}B > plain {payload['plain_bytes']}B, "
        f"scene baked {payload['scene_baked']}"
    )


def test_mcp_bake_material(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_tex_mcp_")
    client = McpClient(blinder_bin)
    start = time.monotonic()
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "textures", "version": "1"},
            },
        )["result"]
        client.notify("notifications/initialized")
        assert "blinder_bake_material" in init["instructions"]
        tools = client.call("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in tools}
        assert "blinder_bake_material" in names
        assert len(names) == 44, sorted(names)
        schema = next(tool for tool in tools if tool["name"] == "blinder_bake_material")
        assert schema["inputSchema"]["properties"]["action"]["enum"] == ["bake_material", "bake_scene", "inspect"]

        client.tool("blinder_scene_reset")
        client.tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Textures",
                    "units": "meters",
                    "materials": {"McpWoodMat": {"preset": "wood"}},
                    "objects": [
                        {
                            "name": "McpWood",
                            "kind": "cube",
                            "params": {"size": 1.0, "calc_uvs": False},
                            "material": "McpWoodMat",
                        }
                    ],
                },
            },
        )
        before = client.tool("blinder_bake_material", {"action": "inspect", "target": "McpWood"})
        assert before["portable"] is False and before["procedural_nodes"] > 0

        out = os.path.join(tmp, "mcp_wood")
        baked = client.tool(
            "blinder_bake_material",
            {
                "action": "bake_material",
                "target": "McpWood",
                "output_dir": out,
                "resolution": 64,
                "samples": 2,
                "pack_orm": True,
                "auto_uv": True,
            },
        )
        assert baked["orm_packed"] is True
        assert os.path.isfile(baked["maps"]["base_color"])
        assert os.path.isfile(baked["orm"])
        after = client.tool("blinder_bake_material", {"action": "inspect", "target": "McpWood"})
        assert after["portable"] is True, after
        colors = {
            role: tex["colorspace"]
            for mat in after["materials"]
            for tex in mat["textures"]
            for role in tex["roles"]
        }
        assert colors["base_color"] == "sRGB"
        assert colors["normal"] == "Non-Color"
        assert colors["roughness"] == "Non-Color"

        api = client.tool("blinder_introspect", {"kind": "api", "module": "textures"})
        fn_names = {item["name"] for item in api["functions"]}
        assert {
            "blinder.bake_material_to_pbr",
            "blinder.bake_scene_materials",
            "blinder.inspect_material_textures",
        } <= fn_names

        assert client.close() == 0
        elapsed = time.monotonic() - start
        print(
            f"[PASS] test_mcp_bake_material ({elapsed:.3f}s): "
            f"44 tools, baked {baked['texture_bytes_total']}B, portable ORM material"
        )
    finally:
        client.force_close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder baked PBR texture tests.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    blinder_bin = os.path.abspath(args.blinder_bin)
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 2
    test_bake_portable_pbr_and_glb(blinder_bin)
    test_mcp_bake_material(blinder_bin)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
