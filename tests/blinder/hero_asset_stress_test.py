#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Combined hero-asset stress test driven through `blinder -c mcp`.

Uses only tools on this main commit: assemble or build a character mesh,
autorig, groom a coat, cloth sim, smart material plus PBR bake, QA export
to GLB and USDZ, a short turntable, and muxed audio.

    python3 tests/blinder/hero_asset_stress_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import wave
from typing import Any


REQUIRED_TOOLS = (
    "blinder_assemble_character",
    "blinder_autorig",
    "blinder_groom_coat",
    "blinder_cloth_sim",
    "blinder_smart_material",
    "blinder_bake_pbr",
    "blinder_export_asset",
    "blinder_qa_validate",
    "blinder_render_video",
    "blinder_mux_audio",
    "blinder_run_python",
    "blinder_inspect_mesh",
    "blinder_scene_reset",
)

TIMEOUT_S = 600


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", str(TIMEOUT_S)],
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

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        is_error, payload = self.tool_raw(name, arguments)
        assert is_error is False, payload
        if isinstance(payload, dict) and payload.get("ok") is False:
            raise AssertionError(f"{name} returned ok=false: {payload}")
        return payload

    def tool_raw(self, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        response = self.call("tools/call", {"name": name, "arguments": arguments})
        assert "result" in response, response
        result = response["result"]
        payload = json.loads(result["content"][0]["text"])
        return bool(result["isError"]), payload

    def python(self, code: str) -> Any:
        payload = self.tool("blinder_run_python", {"code": code, "timeout_s": TIMEOUT_S})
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


def _require_file(path: str, label: str) -> int:
    assert os.path.isfile(path), f"{label} missing: {path}"
    size = os.path.getsize(path)
    assert size > 0, f"{label} is empty: {path}"
    return size


def _write_tone(path: str, *, seconds: float = 0.25, rate: int = 48000) -> None:
    frames = int(seconds * rate)
    with wave.open(path, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        samples = bytearray()
        for index in range(frames):
            value = int(0.35 * 32767.0 * math.sin(2.0 * math.pi * 440.0 * index / rate))
            samples.extend(struct.pack("<h", value))
        handle.writeframes(samples)


def _bake_paths(payload: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    maps = payload.get("maps") or {}
    if isinstance(maps, dict):
        for info in maps.values():
            if isinstance(info, dict) and info.get("filepath"):
                paths.append(str(info["filepath"]))
            elif isinstance(info, str):
                paths.append(info)
    files = payload.get("files") or {}
    if isinstance(files, dict):
        for key in ("albedo", "roughness", "normal", "base_color", "metallic", "ao"):
            value = files.get(key)
            if isinstance(value, str):
                paths.append(value)
    return paths


_BUILD_STANDIN = r"""
import math
import blinder

blinder.clear_scene()
parts = []
parts.append(blinder.create_cylinder(
    "Torso", radius=0.09, depth=0.42, segments=6, location=(0.0, 0.0, 0.95), calc_uvs=False,
))
parts.append(blinder.create_uv_sphere(
    "Head", radius=0.08, segments=6, rings=4, location=(0.0, 0.0, 1.24), calc_uvs=False,
))
arm = (0.0, math.pi / 2.0, 0.0)
parts.append(blinder.create_cylinder(
    "UpperArmL", radius=0.035, depth=0.18, segments=6,
    location=(-0.20, 0.0, 1.08), rotation=arm, calc_uvs=False,
))
parts.append(blinder.create_cylinder(
    "ForearmL", radius=0.03, depth=0.16, segments=6,
    location=(-0.36, 0.0, 1.08), rotation=arm, calc_uvs=False,
))
parts.append(blinder.create_cylinder(
    "UpperArmR", radius=0.035, depth=0.18, segments=6,
    location=(0.20, 0.0, 1.08), rotation=arm, calc_uvs=False,
))
parts.append(blinder.create_cylinder(
    "ForearmR", radius=0.03, depth=0.16, segments=6,
    location=(0.36, 0.0, 1.08), rotation=arm, calc_uvs=False,
))
parts.append(blinder.create_cylinder(
    "ThighL", radius=0.045, depth=0.28, segments=6, location=(-0.08, 0.0, 0.58), calc_uvs=False,
))
parts.append(blinder.create_cylinder(
    "ShinL", radius=0.035, depth=0.26, segments=6, location=(-0.08, 0.0, 0.30), calc_uvs=False,
))
parts.append(blinder.create_cylinder(
    "ThighR", radius=0.045, depth=0.28, segments=6, location=(0.08, 0.0, 0.58), calc_uvs=False,
))
parts.append(blinder.create_cylinder(
    "ShinR", radius=0.035, depth=0.26, segments=6, location=(0.08, 0.0, 0.30), calc_uvs=False,
))
foot = (-math.pi / 2.0, 0.0, 0.0)
parts.append(blinder.create_cylinder(
    "FootL", radius=0.03, depth=0.12, segments=6,
    location=(-0.08, 0.08, 0.05), rotation=foot, calc_uvs=False,
))
parts.append(blinder.create_cylinder(
    "FootR", radius=0.03, depth=0.12, segments=6,
    location=(0.08, 0.08, 0.05), rotation=foot, calc_uvs=False,
))
blinder.sync()
vertices = []
faces = []
offset = 0
for obj in parts:
    matrix = obj.matrix_world
    for vert in obj.data.vertices:
        world = matrix @ vert.co
        vertices.append((float(world.x), float(world.y), float(world.z)))
    for poly in obj.data.polygons:
        faces.append([int(index) + offset for index in poly.vertices])
    offset += len(obj.data.vertices)
blinder.delete(parts)
mesh = blinder.create_mesh("HeroBody", vertices, faces)
blinder.sync()
result = {"mesh": mesh.name, "verts": len(mesh.data.vertices), "faces": len(mesh.data.polygons)}
"""


def _scene_counts(client: McpClient, mesh_name: str, groom_name: str | None) -> dict[str, Any]:
    groom_literal = "None" if not groom_name else repr(groom_name)
    return client.python(f"""
import blinder

mesh = blinder.data.objects[{mesh_name!r}]
arms = [obj for obj in blinder.data.objects if obj.type == "ARMATURE"]
bones = 0
for arm in arms:
    bones = max(bones, len(arm.data.bones))
groom_name = {groom_literal}
curves = 0
if groom_name and groom_name in blinder.data.objects:
    groom = blinder.data.objects[groom_name]
    data = groom.data
    if hasattr(data, "curves"):
        curves = len(data.curves)
    elif hasattr(data, "splines"):
        curves = len(data.splines)
result = {{
    "verts": len(mesh.data.vertices),
    "faces": len(mesh.data.polygons),
    "armatures": len(arms),
    "bones": bones,
    "curves": curves,
    "uv_layers": len(mesh.data.uv_layers),
}}
""")


def _unwrap(client: McpClient, mesh_name: str) -> None:
    client.python(f"""
import blinder

obj = blinder.data.objects[{mesh_name!r}]
if not obj.data.uv_layers:
    blinder.uv_smart_project(obj)
result = {{"uv_layers": len(obj.data.uv_layers)}}
""")


def _decode_non_background(client: McpClient, video_path: str) -> dict[str, Any]:
    return client.python(f"""
from blinder.movie import probe, read_frame

info = probe({video_path!r})
frame = read_frame({video_path!r}, 0)
pixels = frame["pixels"]
width = int(frame["width"])
height = int(frame["height"])
bg = (pixels[0], pixels[1], pixels[2])
non_bg = 0
count = width * height
for index in range(count):
    offset = index * 3
    delta = abs(pixels[offset] - bg[0]) + abs(pixels[offset + 1] - bg[1]) + abs(pixels[offset + 2] - bg[2])
    if delta > 12:
        non_bg += 1
result = {{
    "probe": {{
        "codec": info.get("codec"),
        "frame_count": info.get("frame_count"),
        "width": info.get("width"),
        "height": info.get("height"),
        "audio_codec": info.get("audio_codec"),
    }},
    "non_bg": non_bg,
    "pixels": count,
    "bg": list(bg),
}}
""")


def test_hero_asset_stress(blinder_bin: str) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="hero_asset_stress_")
    client = McpClient(blinder_bin)
    started = time.monotonic()
    summary: dict[str, Any] = {}
    try:
        client.call("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "hero-asset-stress-test", "version": "1"},
        })
        client.notify("notifications/initialized")

        listed = client.call("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in listed}
        missing = [name for name in REQUIRED_TOOLS if name not in names]
        if missing:
            raise AssertionError(
                "Blinder binary is missing required MCP tools: " + ", ".join(missing)
            )

        client.tool("blinder_scene_reset", {})

        mesh_name = "HeroBody"
        assembled = False
        assemble_error = None
        is_error, assembled_payload = client.tool_raw(
            "blinder_assemble_character",
            {
                "output_dir": os.path.join(tmp, "assemble"),
                "name": "Hero",
                "groom": False,
                "cards": False,
                "merge_armatures": False,
                "timeout_s": TIMEOUT_S,
            },
        )
        if (not is_error) and assembled_payload.get("ok") is True and assembled_payload.get("body"):
            assembled = True
            mesh_name = str(assembled_payload["body"])
            print(f"assemble ok body={mesh_name} notes={assembled_payload.get('notes')}")
            existing_rig = assembled_payload.get("body_rig")
            if existing_rig:
                removed = client.tool(
                    "blinder_autorig",
                    {
                        "action": {"remove": {"rig": existing_rig, "keep_weights": False}},
                        "checkpoint": False,
                        "timeout_s": TIMEOUT_S,
                    },
                )
                print(f"removed assemble rig {existing_rig}: committed={removed.get('committed')}")
        else:
            assemble_error = assembled_payload
            print(f"assemble unavailable or failed, building stand-in mesh: {assemble_error}")
            built = client.python(_BUILD_STANDIN)
            mesh_name = str(built["mesh"])
            print(f"stand-in mesh={mesh_name} verts={built['verts']} faces={built['faces']}")

        inspected = client.tool("blinder_inspect_mesh", {"name": mesh_name})
        verts = int(inspected["counts"]["vertices"])
        faces = int(inspected["counts"]["faces"])
        assert verts > 0 and faces > 0, inspected["counts"]
        print(f"mesh {mesh_name} verts={verts} faces={faces}")

        rigged = client.tool(
            "blinder_autorig",
            {
                "action": {
                    "create": {
                        "mesh": mesh_name,
                        "template": "biped",
                        "name": "HeroRig",
                        "weights": {"method": "proximity"},
                    }
                },
                "checkpoint": False,
                "timeout_s": TIMEOUT_S,
            },
        )
        assert rigged.get("committed") is True, rigged
        bones = int(rigged.get("bones") or 0)
        assert bones > 0, rigged
        print(f"autorig rig={rigged.get('rig')} bones={bones}")

        groom_dir = os.path.join(tmp, "groom")
        os.makedirs(groom_dir, exist_ok=True)
        groomed = client.tool(
            "blinder_groom_coat",
            {
                "name": mesh_name,
                "output_dir": groom_dir,
                "pattern": "stripes",
                "style": "clump",
                "count": 8,
                "resolution": 16,
                "seed": 1,
                "timeout_s": TIMEOUT_S,
            },
        )
        groom_name = str(groomed.get("groom") or groomed.get("groom_name") or "")
        assert groom_name, groomed
        print(f"groom={groom_name}")

        cloth_dir = os.path.join(tmp, "cloth")
        os.makedirs(cloth_dir, exist_ok=True)
        cloth = client.tool(
            "blinder_cloth_sim",
            {
                "output_dir": cloth_dir,
                "preset": "flag",
                "frames": 2,
                "columns": 4,
                "rows": 4,
                "timeout_s": TIMEOUT_S,
            },
        )
        assert cloth.get("object") or cloth.get("ok") is not False, cloth
        assert int(cloth.get("frames") or 0) >= 2, cloth
        print(f"cloth object={cloth.get('object')} frames={cloth.get('frames')}")

        _unwrap(client, mesh_name)

        material_dir = os.path.join(tmp, "material")
        os.makedirs(material_dir, exist_ok=True)
        material = client.tool(
            "blinder_smart_material",
            {
                "name": mesh_name,
                "output_dir": material_dir,
                "layer": "edge_wear",
                "resolution": 16,
                "seed": 2,
                "export": False,
                "timeout_s": TIMEOUT_S,
            },
        )
        bake_files = _bake_paths(material)
        print(f"smart_material files={sorted((material.get('files') or {}).keys())}")

        bake_dir = os.path.join(tmp, "bake")
        os.makedirs(bake_dir, exist_ok=True)
        baked = client.tool(
            "blinder_bake_pbr",
            {
                "target": mesh_name,
                "output_dir": bake_dir,
                "maps": ["base_color", "roughness", "normal"],
                "width": 16,
                "height": 16,
                "samples": 1,
                "margin": 2,
                "device": "CPU",
                "timeout_s": TIMEOUT_S,
            },
        )
        bake_files.extend(_bake_paths(baked))
        assert bake_files, {"material": material, "baked": baked}
        bake_sizes = []
        for path in bake_files:
            bake_sizes.append(_require_file(path, "bake map"))
        print(f"bake maps={len(bake_files)} sizes={bake_sizes}")

        qa = client.tool(
            "blinder_qa_validate",
            {
                "targets": [mesh_name],
                "preset": "raw_mesh",
                "timeout_s": TIMEOUT_S,
            },
        )
        assert qa.get("passed") is True, qa
        print(f"qa passed={qa.get('passed')} preset=raw_mesh")

        glb_path = os.path.join(tmp, "hero.glb")
        usdz_path = os.path.join(tmp, "hero.usdz")
        export_args = {
            "targets": [mesh_name, "HeroRig"],
            "qa_enabled": True,
            "qa_preset": "raw_mesh",
            "qa_strict": True,
            "auto_uv": True,
            "timeout_s": TIMEOUT_S,
        }
        glb = client.tool("blinder_export_asset", {**export_args, "filepath": glb_path, "profile": "gltf_glb"})
        usdz = client.tool("blinder_export_asset", {**export_args, "filepath": usdz_path, "profile": "usd_arkit"})
        glb_size = _require_file(glb_path, "GLB")
        usdz_size = _require_file(usdz_path, "USDZ")
        print(f"export glb={glb_size} usdz={usdz_size} glb_ok={glb.get('ok', True)} usdz_ok={usdz.get('ok', True)}")

        video_path = os.path.join(tmp, "hero_turntable.mp4")
        video = client.tool(
            "blinder_render_video",
            {
                "filepath": video_path,
                "move": "turntable",
                "frames": 4,
                "fps": 8,
                "resolution": [64, 64],
                "samples": 2,
                "targets": [mesh_name],
                "device": "CPU",
                "timeout_s": TIMEOUT_S,
            },
        )
        video_size = _require_file(video_path, "turntable video")
        probe = video.get("probe") or {}
        print(f"video bytes={video_size} probe={probe.get('codec')} frames={probe.get('frame_count')}")

        wav_path = os.path.join(tmp, "tone.wav")
        _write_tone(wav_path)
        muxed_path = os.path.join(tmp, "hero_turntable_muxed.mp4")
        muxed = client.tool(
            "blinder_mux_audio",
            {
                "video_path": video_path,
                "output_path": muxed_path,
                "audio": wav_path,
                "timeout_s": TIMEOUT_S,
            },
        )
        muxed_size = _require_file(muxed_path, "muxed video")
        print(f"muxed bytes={muxed_size} probe={muxed.get('probe') or muxed.get('filepath')}")

        counts = _scene_counts(client, mesh_name, groom_name)
        assert counts["verts"] > 0 and counts["faces"] > 0, counts
        assert counts["armatures"] > 0 and counts["bones"] > 0, counts
        assert counts["curves"] > 0, counts

        decoded = _decode_non_background(client, video_path)
        probe_frames = int((decoded.get("probe") or {}).get("frame_count") or probe.get("frame_count") or 0)
        assert probe_frames > 0 or decoded["non_bg"] > 0, decoded
        assert decoded["non_bg"] > 0, decoded
        print(
            f"decoded non_bg={decoded['non_bg']}/{decoded['pixels']} "
            f"probe_frames={decoded['probe'].get('frame_count')}"
        )

        elapsed = time.monotonic() - started
        summary = {
            "assembled": assembled,
            "mesh": mesh_name,
            "verts": counts["verts"],
            "faces": counts["faces"],
            "bones": counts["bones"],
            "curves": counts["curves"],
            "bake_maps": len(bake_files),
            "glb_bytes": glb_size,
            "usdz_bytes": usdz_size,
            "video_bytes": video_size,
            "muxed_bytes": muxed_size,
            "non_bg": decoded["non_bg"],
            "elapsed_s": round(elapsed, 3),
        }
        print(f"summary {json.dumps(summary, sort_keys=True)}")
        return summary
    finally:
        client.close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: hero_asset_stress_test.py BLINDER", file=sys.stderr)
        return 2
    blinder_bin = os.path.abspath(sys.argv[1])
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 1
    test_hero_asset_stress(blinder_bin)
    print("[PASS] hero_asset_stress_test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
