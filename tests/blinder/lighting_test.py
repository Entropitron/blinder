#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Headless tests for studio lighting rigs, Nishita sky, cyclorama backdrops, and Scene IR.

Usage:
    python3 tests/blinder/lighting_test.py /path/to/blinder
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


MARKER = "BLINDER_LIGHTING_JSON:"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 300) -> tuple[subprocess.CompletedProcess[str], float]:
    start = time.monotonic()
    proc = subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)
    return proc, time.monotonic() - start


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER):])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 420) -> tuple[dict[str, Any], float]:
    tmp = tempfile.mkdtemp(prefix="blinder_lighting_")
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

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, resp
        res = resp["result"]
        assert res.get("isError") is False, f"Tool {name} failed: {res['content'][0]['text']}"
        payload = json.loads(res["content"][0]["text"])
        return payload, res["content"]

    def close(self) -> int:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        self.proc.wait(timeout=20)
        return int(self.proc.returncode or 0)

    def force_close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)


SCRIPT = r'''
import json
import math
import os

import blinder
import numpy as np

import blinder

PROCEDURAL = (
    "studio_three_point",
    "softbox_product",
    "outdoor_sun_sky",
    "dramatic_rim",
    "gallery_top",
)


def image_signature(path):
    img = blinder.data.images.load(path, check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        pix = buf.reshape((h, w, 4))
        lum = 0.2126 * pix[:, :, 0] + 0.7152 * pix[:, :, 1] + 0.0722 * pix[:, :, 2]
        sig = []
        ys = np.linspace(0, h, 5, dtype=int)
        xs = np.linspace(0, w, 5, dtype=int)
        for iy in range(4):
            for ix in range(4):
                tile = lum[ys[iy]:ys[iy + 1], xs[ix]:xs[ix + 1]]
                sig.append(round(float(tile.mean()) if tile.size else 0.0, 5))
        return {
            "mean": round(float(lum.mean()), 5),
            "max": round(float(lum.max()), 5),
            "signature": sig,
            "bytes": os.path.getsize(path),
        }
    finally:
        blinder.data.images.remove(img)


def sig_diff(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def make_hero(name="Hero"):
    hero = blinder.create_uv_sphere(name, radius=0.8, segments=24, rings=12, location=(0.25, -0.15, 0.9))
    mat = blinder.create_pbr_material(
        name + "Mat",
        base_color=(0.62, 0.6, 0.56, 1.0),
        roughness=0.42,
        metallic=0.04,
        replace=True,
    )
    blinder.assign_material(hero, mat)
    return hero


def rig_light_names():
    return sorted(
        obj.name
        for obj in blinder.data.objects
        if obj.type == "LIGHT" and obj.get("blinder_lighting_rig")
    )


catalog = blinder.list_lighting_presets()
assert catalog["count"] >= 6, catalog
for name in list(PROCEDURAL) + ["hdri_environment"]:
    assert name in catalog["presets"], name
    assert catalog["presets"][name]["description"]
    assert "intensity" in catalog["presets"][name]["defaults"]

blinder.clear_scene()
empty = blinder.setup_lighting("studio_three_point")
assert empty["subject_center"] == [0.0, 0.0, 0.0], empty["subject_center"]
assert abs(empty["subject_radius"] - 0.5) < 1e-6, empty["subject_radius"]
assert len(empty["lights"]) == 3
assert empty["world"]
blinder.clear_lighting(reset_world=True)

# Selection is never touched, and light distance scales with subject size.
blinder.clear_scene()
keep = blinder.create_cube("KeepMe", size=0.4, location=(3.0, 0.0, 0.2))
keep.select_set(True)
blinder.context.view_layer.objects.active = keep
blinder.create_uv_sphere("Tiny", radius=0.05, location=(0.0, 0.0, 0.05))
tiny = blinder.setup_lighting("studio_three_point", targets="Tiny", replace=True)
assert keep.select_get() is True
assert blinder.context.view_layer.objects.active.name == "KeepMe"
tiny_radius = tiny["subject_radius"]
tiny_dist = math.dist(tiny["lights"][0]["location"], tiny["subject_center"])
assert 0.04 < tiny_radius < 0.08, tiny_radius
blinder.clear_scene()
blinder.create_uv_sphere("Huge", radius=5.0, location=(0.0, 0.0, 5.0))
huge = blinder.setup_lighting("studio_three_point", targets="Huge")
huge_dist = math.dist(huge["lights"][0]["location"], huge["subject_center"])
scale_ratio = (huge_dist / huge["subject_radius"]) / (tiny_dist / tiny_radius)
assert 0.9 <= scale_ratio <= 1.1, (scale_ratio, tiny_dist, tiny_radius, huge_dist, huge["subject_radius"])

stats = {}
for preset in PROCEDURAL:
    blinder.clear_scene()
    make_hero()
    rig = blinder.setup_lighting(
        preset,
        targets="Hero",
        sun_elevation_deg=42.0,
        sun_rotation_deg=30.0,
        air_density=1.0,
        dust_density=1.2,
        strength=1.0,
    )
    if preset == "outdoor_sun_sky":
        world = blinder.data.worlds[rig["world"]]
        sky = next(node for node in world.node_tree.nodes if node.bl_idname == "ShaderNodeTexSky")
        assert sky.sky_type == "MULTIPLE_SCATTERING", sky.sky_type
        assert abs(sky.sun_elevation - math.radians(42.0)) < 1e-4
        assert abs(sky.aerosol_density - 1.2) < 1e-6
        assert rig["lights"] == []
    else:
        assert rig["lights"], preset
        assert all(blinder.data.objects[info["name"]].get("blinder_lighting_rig") for info in rig["lights"])
    lights_before = rig_light_names()
    world_before = blinder.context.scene.world.name
    path = os.path.join(OUTDIR, preset + ".png")
    rendered = blinder.render_view(
        path,
        targets=None,
        view="iso",
        resolution=(96, 96),
        samples=8,
        use_denoising=False,
    )
    assert os.path.isfile(path) and os.path.getsize(path) > 500
    assert rendered["view"]["width"] == 96
    assert rig_light_names() == lights_before, (preset, lights_before, rig_light_names())
    assert blinder.context.scene.world.name == world_before
    stats[preset] = image_signature(path)
    assert stats[preset]["mean"] > 0.02, (preset, stats[preset])
    assert stats[preset]["max"] > 0.05, (preset, stats[preset])

assert stats["softbox_product"]["mean"] > stats["dramatic_rim"]["mean"] * 1.35, stats
names = list(stats)
for i, left in enumerate(names):
    for right in names[i + 1:]:
        delta = sig_diff(stats[left]["signature"], stats[right]["signature"])
        assert delta > 0.01, (left, right, delta, stats[left]["mean"], stats[right]["mean"])

# HDRI / EXR environment, plus a clean error when the file is missing.
missing = None
try:
    blinder.setup_lighting("hdri_environment")
except ValueError as exc:
    missing = str(exc)
assert missing and "hdri" in missing.lower(), missing
missing_path = None
try:
    blinder.setup_lighting("hdri_environment", hdri_path=os.path.join(OUTDIR, "missing.exr"))
except ValueError as exc:
    missing_path = str(exc)
assert missing_path and "missing.exr" in missing_path, missing_path

exr_path = os.path.join(OUTDIR, "lookdev.exr")
env = blinder.data.images.new("lookdev_src", width=64, height=32, alpha=False, float_buffer=True)
pixels = np.zeros(64 * 32 * 4, dtype=np.float32)
pixels[3::4] = 1.0
for y in range(32):
    for x in range(64):
        i = (y * 64 + x) * 4
        if x < 16:
            pixels[i:i + 3] = (6.0, 3.2, 1.1)
        else:
            pixels[i:i + 3] = (0.02, 0.025, 0.04)
env.pixels.foreach_set(pixels)
env.filepath_raw = exr_path
env.file_format = "OPEN_EXR"
env.save()
blinder.data.images.remove(env)
assert os.path.isfile(exr_path) and os.path.getsize(exr_path) > 100

blinder.clear_scene()
make_hero()
hdri = blinder.setup_lighting("hdri_environment", targets="Hero", hdri_path=exr_path, rotation_deg=25.0, strength=1.4)
world = blinder.data.worlds[hdri["world"]]
env_node = next(node for node in world.node_tree.nodes if node.bl_idname == "ShaderNodeTexEnvironment")
assert env_node.image is not None
assert os.path.abspath(blinder.path.abspath(env_node.image.filepath)) == os.path.abspath(exr_path)
hdri_png = os.path.join(OUTDIR, "hdri.png")
blinder.render_view(hdri_png, view="front", resolution=(96, 96), samples=8, use_denoising=False)
hdri_stats = image_signature(hdri_png)
assert hdri_stats["mean"] > 0.02, hdri_stats

# Cyclorama does not steal auto-framing, and clear_lighting leaves the user mesh.
blinder.clear_scene()
make_hero("Framed")
user = blinder.create_cube("KeepMe", size=0.3, location=(2.5, 0.0, 0.15))
plain = blinder.setup_lighting("studio_three_point", targets="Framed", backdrop=False)
plain_view = blinder.render_view(
    os.path.join(OUTDIR, "framed_plain.png"),
    view="front",
    resolution=(96, 96),
    samples=4,
    use_denoising=False,
)
cove = blinder.setup_lighting(
    "studio_three_point",
    targets="Framed",
    backdrop=True,
    backdrop_color=(0.22, 0.22, 0.24, 1.0),
    backdrop_roughness=0.7,
    replace=True,
)
assert cove["backdrop_object"]
backdrop = blinder.data.objects[cove["backdrop_object"]]
assert backdrop.get("blinder_lighting_rig") is True
assert backdrop.data.polygons and backdrop.dimensions.z > cove["subject_radius"]
cove_view = blinder.render_view(
    os.path.join(OUTDIR, "framed_cove.png"),
    view="front",
    resolution=(96, 96),
    samples=4,
    use_denoising=False,
)
plain_dist = plain_view["view"]["distance"]
cove_dist = cove_view["view"]["distance"]
assert cove_dist < plain_dist * 1.2, (plain_dist, cove_dist, cove_view["bounds_world"])
assert abs(cove_view["bounds_world"]["center"][2] - 0.9) < 0.3, cove_view["bounds_world"]
cleared = blinder.clear_lighting()
remaining = sorted(obj.name for obj in blinder.list_objects())
assert remaining == ["Framed", "KeepMe"], remaining
assert not any(obj.get("blinder_lighting_rig") for obj in blinder.data.objects)
assert blinder.data.collections.get("BlinderLightingRig") is None
assert cleared["removed_objects"]
blinder.clear_lighting(reset_world=True)
assert blinder.context.scene.world is None or not blinder.context.scene.world.get("blinder_lighting_rig")

# Scene IR lighting round-trip does not duplicate rig lights into objects.
blinder.clear_scene()
spec = {
    "schema_version": "1.0",
    "name": "LitHero",
    "materials": {"Clay": {"pbr": {"base_color": [0.7, 0.66, 0.6, 1.0], "roughness": 0.4}}},
    "objects": [
        {
            "name": "Hero",
            "kind": "uv_sphere",
            "location": [0.0, 0.0, 0.6],
            "material": "Clay",
            "params": {"radius": 0.6},
        }
    ],
    "lighting": {
        "preset": "studio_three_point",
        "intensity": 1.15,
        "backdrop": True,
        "rotation_deg": 12.0,
    },
}
compiled = blinder.compile_scene_ir(spec)
assert compiled["objects_created"] == ["Hero"]
assert compiled["lighting"]["preset"] == "studio_three_point"
assert compiled["lighting"]["backdrop_object"]
extracted = blinder.extract_scene_ir()
assert [obj["name"] for obj in extracted["objects"]] == ["Hero"]
assert all(obj["kind"] != "light" for obj in extracted["objects"])
assert extracted["lighting"]["preset"] == "studio_three_point"
assert extracted["lighting"]["backdrop"] is True
assert abs(extracted["lighting"]["intensity"] - 1.15) < 1e-6
assert abs(extracted["lighting"]["rotation_deg"] - 12.0) < 1e-6
ir_path = os.path.join(OUTDIR, "lit_hero.blinder.json")
saved = blinder.save_scene_ir(ir_path)
assert saved["object_count"] == 1
blinder.clear_scene()
assert blinder.list_objects() == []
loaded = blinder.load_scene_ir(ir_path)
assert loaded["objects_created"] == ["Hero"]
reloaded = blinder.extract_scene_ir()
assert [obj["name"] for obj in reloaded["objects"]] == ["Hero"]
assert reloaded["lighting"]["preset"] == "studio_three_point"
assert reloaded["lighting"]["backdrop"] is True
assert any(obj.type == "LIGHT" and obj.get("blinder_lighting_rig") for obj in blinder.data.objects)
patched = blinder.patch_scene_ir(
    None,
    {"set_lighting": {"preset": "dramatic_rim", "backdrop": False, "intensity": 0.8}},
    recompile=True,
)
assert patched["diff"]["lighting_changed"] is True
assert patched["spec"]["lighting"]["preset"] == "dramatic_rim"
assert patched["spec"]["lighting"]["backdrop"] is False
live = blinder.extract_scene_ir()
assert live["lighting"]["preset"] == "dramatic_rim"
assert live["lighting"]["backdrop"] is False
assert [obj["name"] for obj in live["objects"]] == ["Hero"]

# A render-only preset is removed afterwards, including its temporary world.
blinder.clear_scene()
make_hero("Temp")
before_objs = set(blinder.data.objects.keys())
before_worlds = set(blinder.data.worlds.keys())
temp_path = os.path.join(OUTDIR, "temp_preset.png")
temp_view = blinder.render_view(
    temp_path,
    lighting_preset="gallery_top",
    resolution=(64, 64),
    samples=4,
    use_denoising=False,
)
assert os.path.isfile(temp_path)
assert image_signature(temp_path)["mean"] > 0.02
assert set(blinder.data.objects.keys()) == before_objs
assert blinder.data.collections.get("__blinder_render_lighting") is None
assert not any(obj.get("blinder_lighting_rig") for obj in blinder.data.objects)
assert set(blinder.data.worlds.keys()) == before_worlds or (
    blinder.context.scene.world is None or not blinder.context.scene.world.get("blinder_lighting_rig")
)
assert temp_view["view"]["bytes"] > 200

payload = {
    "means": {name: stats[name]["mean"] for name in stats},
    "hdri_mean": hdri_stats["mean"],
    "plain_distance": round(plain_dist, 4),
    "cove_distance": round(cove_dist, 4),
    "scale_ratio": round(scale_ratio, 4),
    "saved_objects": saved["object_count"],
}
print("BLINDER_LIGHTING_JSON:" + json.dumps(payload))
'''


def test_lighting_presets_backdrop_and_scene_ir(blinder_bin: str) -> None:
    payload, elapsed = launch_script(blinder_bin, SCRIPT)
    means = payload["means"]
    assert means["softbox_product"] > means["dramatic_rim"]
    print(
        f"[PASS] test_lighting_presets_backdrop_and_scene_ir ({elapsed:.3f}s): "
        f"means={means} hdri={payload['hdri_mean']} "
        f"frame {payload['plain_distance']}->{payload['cove_distance']} scale={payload['scale_ratio']}"
    )


def test_mcp_lighting_tool_and_render(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    start = time.monotonic()
    try:
        init = client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "lighting", "version": "1"}},
        )["result"]
        client.notify("notifications/initialized")
        assert "blinder_setup_lighting" in init["instructions"]
        assert "blinder://lighting/presets" in init["instructions"]

        tools = client.call("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in tools}
        assert "blinder_setup_lighting" in names
        assert len(names) == 52, sorted(names)
        schema = next(tool for tool in tools if tool["name"] == "blinder_setup_lighting")
        assert schema["inputSchema"]["properties"]["action"]["enum"] == ["setup", "clear", "presets"]

        resources = client.call("resources/list")["result"]["resources"]
        uris = {item["uri"] for item in resources}
        assert "blinder://lighting/presets" in uris
        assert len(uris) == 7, sorted(uris)
        catalog = json.loads(client.call("resources/read", {"uri": "blinder://lighting/presets"})["result"]["contents"][0]["text"])
        assert "outdoor_sun_sky" in catalog["presets"]
        assert catalog["count"] >= 6

        listed, _ = client.tool("blinder_setup_lighting", {"action": "presets"})
        assert "studio_three_point" in listed["presets"]

        client.tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Lighting",
                    "units": "meters",
                    "objects": [
                        {"name": "McpOrb", "kind": "uv_sphere", "params": {"radius": 0.7}, "location": [0.0, 0.0, 0.7]}
                    ],
                },
            },
        )
        setup, _ = client.tool(
            "blinder_setup_lighting",
            {
                "action": "setup",
                "preset": "softbox_product",
                "targets": ["McpOrb"],
                "intensity": 1.1,
                "backdrop": True,
            },
        )
        assert setup["preset"] == "softbox_product"
        assert len(setup["lights"]) == 3
        assert setup["backdrop_object"]
        assert abs(setup["subject_center"][2] - 0.7) < 0.05

        view, content = client.tool(
            "blinder_render_view",
            {"view": "iso", "resolution": [64, 64], "samples": 4, "targets": ["McpOrb"]},
        )
        assert view["view"]["width"] == 64
        assert len(content) == 2 and content[1]["type"] == "image" and content[1]["mimeType"] == "image/png"
        raw = __import__("base64").b64decode(content[1]["data"])
        assert raw.startswith(PNG_SIGNATURE)
        summary, _ = client.tool("blinder_scene_summary")
        assert summary["object_count"] >= 2

        cleared, _ = client.tool("blinder_setup_lighting", {"action": "clear", "reset_world": True})
        assert cleared["removed_objects"]
        after, _ = client.tool("blinder_scene_summary")
        assert sorted(obj["name"] for obj in after["objects"]) == ["McpOrb"], after
    finally:
        client.force_close()
    print(f"[PASS] test_mcp_lighting_tool_and_render ({time.monotonic() - start:.3f}s)")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder executable")
    args = parser.parse_args()
    blinder_bin = os.path.abspath(args.blinder)
    if not os.path.isfile(blinder_bin):
        print(f"blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 2
    test_lighting_presets_backdrop_and_scene_ir(blinder_bin)
    test_mcp_lighting_tool_and_render(blinder_bin)
    print("ALL LIGHTING TESTS PASSED.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        raise SystemExit(1)
