#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""USD VariantSets, material override layers, headless animation, and turntable renders.

Usage:
    python3 tests/blinder/usd_anim_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import queue
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from typing import Any


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
RPC_TIMEOUT_S = 180.0


def parse_png_dimensions(raw: bytes) -> tuple[int, int]:
    if len(raw) < 24 or raw[:8] != PNG_SIGNATURE or raw[12:16] != b"IHDR":
        raise AssertionError(f"Invalid PNG bytes (len={len(raw)}, head={raw[:16]!r})")
    return struct.unpack(">II", raw[16:24])


def run_python(blinder_bin: str, source: str, *, timeout: int = 300) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_usd_anim_script_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent(source).lstrip("\n"))
        proc = subprocess.run(
            [blinder_bin, "--python", script_path],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        for line in reversed(proc.stdout.splitlines()):
            if line.startswith("RESULT_JSON:"):
                return json.loads(line[len("RESULT_JSON:") :])
        raise AssertionError(f"Missing RESULT_JSON marker.\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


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
        self._stdout_q: queue.Queue[str | None] = queue.Queue()
        self._stderr_lines: list[str] = []
        self._next_id = 0

        def _pump_stdout() -> None:
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                self._stdout_q.put(line)
            self._stdout_q.put(None)

        def _pump_stderr() -> None:
            assert self.proc.stderr is not None
            for line in self.proc.stderr:
                self._stderr_lines.append(line)

        self._t_out = threading.Thread(target=_pump_stdout, daemon=True)
        self._t_err = threading.Thread(target=_pump_stderr, daemon=True)
        self._t_out.start()
        self._t_err.start()

    def call(self, method: str, params: dict[str, Any] | None = None, *, timeout: float = RPC_TIMEOUT_S) -> dict[str, Any]:
        self._next_id += 1
        req: dict[str, Any] = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            req["params"] = params
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(req) + "\n")
        self.proc.stdin.flush()
        try:
            line = self._stdout_q.get(timeout=timeout)
        except queue.Empty as exc:
            raise AssertionError(f"Timeout waiting for {method}. STDERR:\n{''.join(self._stderr_lines)}") from exc
        if not line:
            raise AssertionError(f"EOF waiting for {method}. STDERR:\n{''.join(self._stderr_lines)}")
        resp = json.loads(line)
        assert resp.get("id") == self._next_id, resp
        return resp

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def tool_raw(self, name: str, arguments: dict[str, Any] | None = None, *, expect_error: bool = False) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, resp
        res = resp["result"]
        if expect_error:
            assert res["isError"] is True, res
        else:
            assert res["isError"] is False, f"Tool {name} failed: {res['content'][0]['text']}\nSTDERR:\n{''.join(self._stderr_lines)}"
        return res

    def tool(self, name: str, arguments: dict[str, Any] | None = None, *, expect_error: bool = False) -> dict[str, Any]:
        res = self.tool_raw(name, arguments, expect_error=expect_error)
        return json.loads(res["content"][0]["text"])

    def close(self) -> int:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        self.proc.wait(timeout=20)
        return int(self.proc.returncode or 0)

    def force_close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)


def test_usd_animation_and_turntable(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_usd_anim_")
    start = time.monotonic()
    try:
        variant_path = os.path.join(tmp, "asset_variants.usda")
        override_path = os.path.join(tmp, "lookdev_override.usda")
        base_path = os.path.join(tmp, "base_geo.usda")
        ref_path = os.path.join(tmp, "hero_geo.usd")
        ir_path = os.path.join(tmp, "mover.blinder.json")
        render_dir = os.path.join(tmp, "turntable")
        script = f"""
import json, math, os
import blinder
from mathutils import Vector
import blinder

OUT = {tmp!r}
variant_path = {variant_path!r}
override_path = {override_path!r}
base_path = {base_path!r}
ref_path = {ref_path!r}
ir_path = {ir_path!r}
render_dir = {render_dir!r}

with open(base_path, "w", encoding="utf-8") as fh:
    fh.write('#usda 1.0\\n(\\n    upAxis = "Y"\\n)\\ndef Xform "Asset" {{}}\\n')
with open(ref_path, "w", encoding="utf-8") as fh:
    fh.write('#usda 1.0\\n(\\n    defaultPrim = "Hero"\\n    upAxis = "Y"\\n)\\ndef Xform "Hero" {{}}\\n')

variant = blinder.create_usd_variant_set(
    variant_path,
    "/Asset",
    "shading",
    {{
        "Red": {{
            "color": [1.0, 0.0, 0.0],
            "metallic": 0.1,
            "roughness": 0.4,
            "attributes": {{"double3 xformOp:scale": [1.0, 1.0, 1.0]}},
        }},
        "Hero": {{"reference": ref_path, "payload": "hero_payload.usdc"}},
        "Blue": {{"base_color": [0.0, 0.2, 1.0], "roughness": 0.2}},
    }},
    default_variant="Red",
    base_layer=base_path,
)
text = open(variant_path, "r", encoding="utf-8").read()
assert text.startswith("#usda 1.0"), text[:40]
assert 'prepend variantSets = "shading"' in text
assert 'string shading = "Red"' in text
assert "prepend references = @" in text and "hero_geo.usd" in text
assert "prepend payload = @" in text
assert "UsdPreviewSurface" in text and "primvars:displayColor" in text
assert "xformOp:scale" in text
assert "@./base_geo.usda@" in text
assert variant["variants"] == ["Blue", "Hero", "Red"]
assert variant["default_variant"] == "Red"
assert variant["prim_path"] == "/Asset"
assert variant["variant_set_name"] == "shading"
assert len(variant["sha256"]) == 64 and variant["bytes"] == os.path.getsize(variant_path)

override = blinder.create_usd_material_override_layer(
    override_path,
    base_path,
    [
        {{
            "prim_path": "/Asset/Body",
            "material_name": "Paint",
            "base_color": [0.8, 0.1, 0.1],
            "metallic": 0.0,
            "roughness": 0.45,
            "emissive_color": [0.0, 0.0, 0.0],
            "opacity": 1.0,
        }},
        {{
            "prim_path": "/Asset/Trim",
            "material_name": "Metal",
            "base_color": [0.72, 0.74, 0.76],
            "metallic": 1.0,
            "roughness": 0.25,
        }},
    ],
)
look = open(override_path, "r", encoding="utf-8").read()
assert look.startswith("#usda 1.0")
assert "subLayers" in look and "@./base_geo.usda@" in look
assert 'def Scope "Looks"' in look
assert 'def Material "Paint"' in look and 'def Material "Metal"' in look
assert 'over "Asset"' in look and 'over "Body"' in look and 'over "Trim"' in look
assert "rel material:binding = </Looks/Paint>" in look
assert "rel material:binding = </Looks/Metal>" in look
assert "UsdPreviewSurface" in look
assert override["binding_count"] == 2
assert override["materials"] == ["Metal", "Paint"]
assert override["target_layer"] == "./base_geo.usda"
assert len(override["sha256"]) == 64

# Keyframes: selection is preserved and LINEAR evaluation matches Blender 5.3 fcurves.
blinder.clear_scene()
cube = blinder.create_cube("AnimCube", size=1.0, location=(0.0, 0.0, 0.0))
other = blinder.create_cube("Other", size=0.5, location=(3.0, 0.0, 0.0))
blinder.sync()
view_layer = blinder.context.view_layer
for obj in view_layer.objects:
    obj.select_set(obj.name == "Other")
view_layer.objects.active = other
keys = blinder.set_keyframes(
    "AnimCube",
    [
        {{"frame": 1, "location": [0.0, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0]}},
        {{"frame": 10, "location": [1.0, 0.0, 0.0], "rotation": [0.0, 0.0, math.pi / 2.0]}},
        {{"frame": 20, "location": [2.0, 2.0, 0.0]}},
    ],
    interpolation="LINEAR",
    frame_start=1,
    frame_end=20,
)
assert keys["object"] == "AnimCube"
assert keys["frames"] == [1, 10, 20]
assert keys["keyframe_count"] == 15, keys
assert keys["interpolation"] == "LINEAR"
assert keys["frame_range"] == [1, 20]
selected = sorted(obj.name for obj in view_layer.objects if obj.select_get())
assert selected == ["Other"], selected
assert view_layer.objects.active.name == "Other"
scene = blinder.context.scene
assert scene.frame_start == 1 and scene.frame_end == 20

def _close(actual, expected, eps=1e-4):
    assert abs(float(actual) - float(expected)) <= eps, (actual, expected)

scene.frame_set(1)
_close(cube.location.x, 0.0)
_close(cube.location.y, 0.0)
_close(cube.rotation_euler.z, 0.0)
scene.frame_set(5)
_close(cube.location.x, 4.0 / 9.0)
_close(cube.rotation_euler.z, (4.0 / 9.0) * (math.pi / 2.0))
scene.frame_set(10)
_close(cube.location.x, 1.0)
_close(cube.rotation_euler.z, math.pi / 2.0)
sampled_api = blinder.set_frame(10, targets=["AnimCube"])
assert sampled_api["frame_current"] == 10, sampled_api
_close(sampled_api["objects"][0]["location"][0], 1.0)
_close(sampled_api["objects"][0]["location"][1], 0.0)
scene.frame_set(15)
_close(cube.location.x, 1.5)
_close(cube.location.y, 1.0)
scene.frame_set(20)
_close(cube.location.x, 2.0)
_close(cube.location.y, 2.0)

blinder.set_keyframes(
    "Other",
    [{{"frame": 1, "rotation_degrees": [0.0, 0.0, 90.0]}}],
    interpolation="LINEAR",
)
scene.frame_set(1)
_close(other.rotation_euler.z, math.pi / 2.0)

# Object + camera turntables, then clear.
blinder.clear_scene()
spin = blinder.create_cube("Spin", size=1.0, location=(1.0, 0.0, 0.0))
tt = blinder.create_turntable(["Spin"], frames=36, start_frame=1, axis="Z", revolutions=1.0, mode="object")
assert tt["mode"] == "object" and tt["end_frame"] == 36 and tt["frames"] == 36
assert tt["axis"] == "Z"
rig = blinder.get_object(tt["rig_name"])
assert rig.type == "EMPTY"
assert spin.parent == rig
scene.frame_set(1)
assert (Vector(spin.matrix_world.translation) - Vector((1.0, 0.0, 0.0))).length < 1e-4
assert abs(rig.rotation_euler.z) < 1e-4
scene.frame_set(19)
assert abs(rig.rotation_euler.z - math.pi) < 1e-3, rig.rotation_euler.z
scene.frame_set(36)
expected_end = math.tau * 35.0 / 36.0 if hasattr(math, "tau") else (2.0 * math.pi * 35.0 / 36.0)
assert abs(rig.rotation_euler.z - expected_end) < 1e-3, (rig.rotation_euler.z, expected_end)
scene.frame_set(37)
full = 2.0 * math.pi
delta = (rig.rotation_euler.z - full + math.pi) % (2.0 * math.pi) - math.pi
assert abs(delta) < 1e-3, rig.rotation_euler.z
assert scene.frame_end == 36

cam_tt = blinder.create_turntable(["Spin"], frames=8, start_frame=1, axis="Z", mode="camera", rig_name="OrbitCam")
assert cam_tt["mode"] == "camera" and cam_tt["end_frame"] == 8
cam = blinder.get_object("OrbitCam")
assert cam.type == "CAMERA"
assert scene.camera == cam
center = Vector(cam_tt["center"])

def _polar(loc):
    return math.atan2(loc.x - center.x, -(loc.y - center.y))

scene.frame_set(1)
loc0 = cam.location.copy()
forward = -cam.matrix_world.to_3x3().col[2]
to_center = (center - cam.location).normalized()
assert forward.angle(to_center) < 0.05, forward.angle(to_center)
scene.frame_set(3)
delta_az = (_polar(cam.location) - _polar(loc0) + math.pi) % (2.0 * math.pi) - math.pi
assert abs(delta_az - math.radians(90.0)) < 0.05, delta_az
scene.frame_set(9)
assert (cam.location - loc0).length < 1e-3, (tuple(cam.location), tuple(loc0))

cleared = blinder.clear_animation()
assert "BlinderTurntableRig" in cleared["cleared_objects"]
assert "OrbitCam" in cleared["cleared_objects"]
assert rig.animation_data is None and cam.animation_data is None
assert scene.frame_current == 1

# Turntable render: 4 frames + contact sheet, no leftover cameras/lights/temps.
blinder.clear_scene()
blinder.create_cube("Hero", size=1.2, location=(0.0, 0.0, 0.6))
cams_before = set(blinder.data.cameras.keys())
lights_before = set(blinder.data.lights.keys())
objs_before = set(blinder.data.objects.keys())
worlds_before = set(blinder.data.worlds.keys())
rendered = blinder.render_turntable(
    render_dir,
    targets=["Hero"],
    frames=4,
    elevation_deg=25.0,
    resolution=(64, 64),
    samples=2,
    mode="beauty",
    engine="CYCLES",
    contact_sheet=True,
    sheet_columns=2,
)
assert rendered["frame_count"] == 4
assert rendered["resolution"] == [64, 64]
assert rendered["mode"] == "beauty"
assert set(blinder.data.cameras.keys()) == cams_before
assert set(blinder.data.lights.keys()) == lights_before
assert set(blinder.data.objects.keys()) == objs_before
assert set(blinder.data.worlds.keys()) == worlds_before
assert not any(name.startswith("__blinder") for name in blinder.data.objects.keys())
angles = []
for index, frame in enumerate(rendered["frames"]):
    assert frame["index"] == index
    assert os.path.basename(frame["filepath"]) == f"frame_{{index:04d}}.png"
    assert frame["width"] == 64 and frame["height"] == 64
    img = blinder.data.images.load(frame["filepath"], check_existing=False)
    try:
        import numpy as np
        buf = np.empty(img.size[0] * img.size[1] * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        assert float(buf.max() - buf.min()) > 0.02, (frame["filepath"], float(buf.max()), float(buf.min()))
    finally:
        blinder.data.images.remove(img)
    angles.append(frame["angle_deg"])
assert angles == [0.0, 90.0, 180.0, 270.0], angles
sheet = rendered["contact_sheet"]
assert sheet and os.path.basename(sheet) == "turntable_sheet.png"
sheet_img = blinder.data.images.load(sheet, check_existing=False)
try:
    # 2 columns, pad 8: 2*64 + 3*8 = 152.
    assert tuple(sheet_img.size) == (152, 152), tuple(sheet_img.size)
finally:
    blinder.data.images.remove(sheet_img)

# Scene IR animation round-trip.
blinder.clear_scene()
spec = {{
    "schema_version": "1.0",
    "name": "MoverScene",
    "objects": [
        {{"name": "Mover", "kind": "cube", "params": {{"size": 1.0}}, "location": [0.0, 0.0, 0.0]}},
    ],
    "animation": [
        {{
            "type": "keyframes",
            "target": "Mover",
            "interpolation": "LINEAR",
            "keyframes": [
                {{"frame": 1, "location": [0.0, 0.0, 0.0]}},
                {{"frame": 10, "location": [0.0, 0.0, 3.0]}},
            ],
        }}
    ],
}}
compiled = blinder.compile_scene_ir(spec)
assert compiled["animation_applied"] and compiled["animation_applied"][0]["object"] == "Mover"
saved = blinder.save_scene_ir(ir_path)
doc = json.loads(open(ir_path, "r", encoding="utf-8").read())
assert doc["animation"][0]["type"] == "keyframes"
assert doc["animation"][0]["target"] == "Mover"
assert doc["animation"][0]["keyframes"][1]["location"][2] == 3.0
blinder.clear_scene()
assert len(blinder.list_objects()) == 0
loaded = blinder.load_scene_ir(ir_path)
assert loaded["objects_created"] == ["Mover"]
mover = blinder.get_object("Mover")
blinder.context.scene.frame_set(1)
_close(mover.location.z, 0.0)
blinder.context.scene.frame_set(10)
_close(mover.location.z, 3.0)

patched = blinder.patch_scene_ir(
    ir_path,
    {{
        "set_animation": [
            {{
                "type": "turntable",
                "targets": ["Mover"],
                "frames": 8,
                "axis": "Z",
                "mode": "object",
                "rig_name": "IrRig",
            }}
        ]
    }},
    save=True,
    recompile=True,
)
assert patched["diff"]["animation_changed"] is True, patched["diff"]
assert blinder.get_object("IrRig").type == "EMPTY"
assert blinder.get_object("Mover").parent.name == "IrRig"
blinder.context.scene.frame_set(1)
assert abs(blinder.get_object("IrRig").rotation_euler.z) < 1e-3
blinder.context.scene.frame_set(5)
assert abs(blinder.get_object("IrRig").rotation_euler.z - math.pi) < 1e-3
api_ref = blinder.get_api_reference(module="animation")
names = {{item["name"] for item in api_ref["functions"]}}
assert {{"blinder.set_keyframes", "blinder.create_turntable", "blinder.render_turntable", "blinder.clear_animation"}} <= names

print("RESULT_JSON:" + json.dumps({{
    "ok": True,
    "variant_bytes": variant["bytes"],
    "override_bytes": override["bytes"],
    "sheet": sheet,
    "saved_bytes": saved["bytes"],
}}))
"""
        # The script is an f-string; escape braces that belong to the Blinder script were doubled.
        res = run_python(blinder_bin, script)
        assert res["ok"] is True
        elapsed = time.monotonic() - start
        print(
            f"[PASS] test_usd_animation_and_turntable ({elapsed:.3f}s): "
            f"variant {res['variant_bytes']}B, lookdev {res['override_bytes']}B, "
            f"keyframes+turntable+sheet, scene IR {res['saved_bytes']}B"
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_mcp_usd_and_animation_tools(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_usd_anim_mcp_")
    client = McpClient(blinder_bin)
    start = time.monotonic()
    try:
        init = client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "usd-anim", "version": "1.0"}},
        )["result"]
        client.notify("notifications/initialized")
        assert "variant" in init["instructions"].lower() or "Variant" in init["instructions"]
        assert "blinder_render_turntable" in init["instructions"]
        assert "blinder_animate" in init["instructions"]

        tools = client.call("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in tools}
        assert "blinder_animate" in names and "blinder_render_turntable" in names
        assert "blinder_rig" in names
        assert "blinder_optimize_mesh" in names
        assert "blinder_bake_material" in names
        assert "blinder_generate_report" in names
        assert len(names) == 43, sorted(names)
        rig_schema = next(tool for tool in tools if tool["name"] == "blinder_rig")
        assert "set_pose" in rig_schema["inputSchema"]["properties"]["action"]["enum"]
        usd_schema = next(tool for tool in tools if tool["name"] == "blinder_usd_stage")
        assert usd_schema["inputSchema"]["properties"]["action"]["enum"] == [
            "inspect",
            "compose",
            "variant_set",
            "material_override",
        ]
        anim_schema = next(tool for tool in tools if tool["name"] == "blinder_animate")
        assert anim_schema["inputSchema"]["properties"]["action"]["enum"] == [
            "set_keyframes",
            "set_frame",
            "turntable",
            "clear",
        ]

        base = os.path.join(tmp, "base.usda")
        with open(base, "w", encoding="utf-8") as fh:
            fh.write('#usda 1.0\n(\n    upAxis = "Y"\n)\ndef Xform "Asset" {}\n')
        variant_out = os.path.join(tmp, "variants.usda")
        variant = client.tool(
            "blinder_usd_stage",
            {
                "action": "variant_set",
                "output_usda": variant_out,
                "prim_path": "/Asset",
                "variant_set_name": "look",
                "default_variant": "Clay",
                "base_layer": base,
                "variants": {
                    "Clay": {"color": [0.7, 0.7, 0.72], "roughness": 0.8},
                    "Hero": {"reference": "hero.usd"},
                },
            },
        )
        usda = open(variant_out, "r", encoding="utf-8").read()
        assert usda.startswith("#usda 1.0")
        assert 'prepend variantSets = "look"' in usda
        assert 'string look = "Clay"' in usda
        assert "prepend references = @./hero.usd@" in usda
        assert "UsdPreviewSurface" in usda
        assert variant["default_variant"] == "Clay"
        assert variant["variants"] == ["Clay", "Hero"]

        look_out = os.path.join(tmp, "look.usda")
        look = client.tool(
            "blinder_usd_stage",
            {
                "action": "material_override",
                "output_usda": look_out,
                "target_layer": base,
                "bindings": [
                    {
                        "prim_path": "/Asset",
                        "material_name": "StudioPaint",
                        "base_color": [0.2, 0.4, 0.9],
                        "metallic": 0.0,
                        "roughness": 0.3,
                    }
                ],
            },
        )
        look_text = open(look_out, "r", encoding="utf-8").read()
        assert "subLayers" in look_text and 'def Scope "Looks"' in look_text
        assert 'over "Asset"' in look_text
        assert "rel material:binding = </Looks/StudioPaint>" in look_text
        assert look["binding_count"] == 1 and look["materials"] == ["StudioPaint"]

        client.tool("blinder_scene_reset")
        client.tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Anim",
                    "units": "meters",
                    "objects": [{"name": "Box", "kind": "cube", "params": {"size": 1.0}, "location": [0.0, 0.0, 0.0]}],
                },
            },
        )
        animated = client.tool(
            "blinder_animate",
            {
                "action": "set_keyframes",
                "target": "Box",
                "interpolation": "LINEAR",
                "frame_start": 1,
                "frame_end": 10,
                "keyframes": [
                    {"frame": 1, "location": [0, 0, 0]},
                    {"frame": 10, "location": [0, 4, 0]},
                ],
            },
        )
        assert animated["object"] == "Box" and animated["keyframe_count"] == 6
        assert animated["frames"] == [1, 10] and animated["frame_range"] == [1, 10], animated
        assert animated["interpolation"] == "LINEAR"
        sampled = client.tool("blinder_animate", {"action": "set_frame", "frame": 10, "targets": ["Box"]})
        box = next(obj for obj in sampled["objects"] if obj["name"] == "Box")
        assert sampled["frame_current"] == 10, sampled
        assert [round(v, 4) for v in box["location"]] == [0.0, 4.0, 0.0], box
        summary = client.tool("blinder_scene_summary")
        summary_box = next(obj for obj in summary["objects"] if obj["name"] == "Box")
        assert summary["frame_current"] == 10, summary
        assert [round(v, 4) for v in summary_box["location"]] == [0.0, 4.0, 0.0], summary_box

        turned = client.tool(
            "blinder_animate",
            {"action": "turntable", "targets": ["Box"], "frames": 8, "mode": "object", "rig_name": "McpRig"},
        )
        assert turned["mode"] == "object" and turned["rig_name"] == "McpRig" and turned["end_frame"] == 8
        cleared = client.tool("blinder_animate", {"action": "clear", "targets": ["McpRig"]})
        assert cleared["cleared_objects"] == ["McpRig"]

        api_info = client.tool("blinder_introspect", {"kind": "api", "module": "animation", "search": "turntable"})
        fn_names = {item["name"] for item in api_info["functions"]}
        assert "blinder.render_turntable" in fn_names and "blinder.create_turntable" in fn_names

        client.tool("blinder_scene_reset")
        client.tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Anim",
                    "units": "meters",
                    "objects": [{"name": "Hero", "kind": "cube", "params": {"size": 1.0}, "location": [0.0, 0.0, 0.5]}],
                },
            },
        )
        raw = client.tool_raw(
            "blinder_render_turntable",
            {
                "output_dir": os.path.join(tmp, "mcp_turntable"),
                "targets": ["Hero"],
                "frames": 4,
                "resolution": [48, 48],
                "samples": 2,
                "sheet_columns": 2,
                "contact_sheet": True,
                "elevation_deg": 25,
            },
        )
        payload = json.loads(raw["content"][0]["text"])
        assert payload["frame_count"] == 4
        assert [frame["angle_deg"] for frame in payload["frames"]] == [0.0, 90.0, 180.0, 270.0]
        assert len(raw["content"]) >= 2 and raw["content"][1]["type"] == "image"
        assert raw["content"][1]["mimeType"] == "image/png"
        png = base64.b64decode(raw["content"][1]["data"])
        assert parse_png_dimensions(png) == (120, 120), parse_png_dimensions(png)
        assert os.path.isfile(payload["contact_sheet"])

        assert client.close() == 0
        elapsed = time.monotonic() - start
        print(
            f"[PASS] test_mcp_usd_and_animation_tools ({elapsed:.3f}s): "
            f"43 tools, variant+lookdev USDA, animate/clear, inline turntable sheet {len(png)}B"
        )
    finally:
        client.force_close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder USD variant, material override, and animation tests.")
    parser.add_argument("blinder_bin", help="Path to the installed blinder executable.")
    args = parser.parse_args()
    test_usd_animation_and_turntable(args.blinder_bin)
    test_mcp_usd_and_animation_tools(args.blinder_bin)
    print("All Blinder USD/animation tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
