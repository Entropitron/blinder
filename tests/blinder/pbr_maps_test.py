#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""PBR image maps export inside GLB and USDZ, with no missing_texture finding.

Usage:
    python3 tests/blinder/pbr_maps_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import struct
import subprocess
import tempfile
import zipfile
import zlib
from typing import Any


def write_png(path: str, rgb: tuple[int, int, int]) -> None:
    """Write a 2x2 solid PNG with the stdlib. Nothing is committed."""
    width = height = 2
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    with open(path, "wb") as handle:
        handle.write(png)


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


def glb_json(path: str) -> dict[str, Any]:
    raw = open(path, "rb").read()
    if len(raw) < 20 or raw[:4] != b"glTF":
        raise AssertionError(f"{path} is not a GLB ({len(raw)} bytes)")
    offset = 12
    while offset + 8 <= len(raw):
        chunk_len, chunk_type = struct.unpack_from("<II", raw, offset)
        chunk = raw[offset + 8 : offset + 8 + chunk_len]
        offset += 8 + chunk_len
        if chunk_type == 0x4E4F534A:
            return json.loads(chunk)
    raise AssertionError(f"{path} has no JSON chunk")


def test_pbr_texture_maps(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    tmp = tempfile.mkdtemp(prefix="blinder_pbr_maps_")
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pbr-maps", "version": "1.0"},
            },
        )
        assert "result" in init, init
        client.notify("notifications/initialized")

        paths = {
            "base_color_image": f"{tmp}/base.png",
            "metallic_image": f"{tmp}/metal.png",
            "roughness_image": f"{tmp}/rough.png",
            "normal_image": f"{tmp}/normal.png",
        }
        write_png(paths["base_color_image"], (220, 40, 30))
        write_png(paths["metallic_image"], (0, 0, 0))
        write_png(paths["roughness_image"], (128, 128, 128))
        write_png(paths["normal_image"], (128, 128, 255))

        missing = client.tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "MissingMap",
                    "materials": {"Paint": {"pbr": {"base_color_image": f"{tmp}/no-such.png"}}},
                    "objects": [{"name": "Box", "kind": "cube", "material": "Paint"}],
                },
            },
            expect_error=True,
        )
        assert "does not exist" in missing["error"], missing

        blended = client.tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Translucent",
                    "materials": {
                        "Glass": {
                            "pbr": {
                                "base_color_image": paths["base_color_image"],
                                "alpha": 0.4,
                                "alpha_mode": "BLEND",
                            }
                        }
                    },
                    "objects": [{"name": "Box", "kind": "cube", "material": "Glass"}],
                },
            },
        )
        client.tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Textured",
                    "units": "meters",
                    "qa_preset": "web_gltf",
                    "materials": {
                        "Paint": {
                            "pbr": {
                                "base_color": [0.8, 0.2, 0.1, 1.0],
                                "metallic": 0.0,
                                "roughness": 0.45,
                                **paths,
                            }
                        }
                    },
                    "objects": [
                        {"name": "Box", "kind": "cube", "params": {"size": 1.0}, "material": "Paint"},
                    ],
                },
            },
        )
        colors = client.tool(
            "blinder_run_python",
            {
                "code": (
                    "mat = blinder.data.materials['Paint']\n"
                    "found = {}\n"
                    "for node in mat.node_tree.nodes:\n"
                    "    if node.type == 'TEX_IMAGE' and node.image is not None:\n"
                    "        found[node.label] = node.image.colorspace_settings.name\n"
                    "alpha = None\n"
                    "for node in mat.node_tree.nodes:\n"
                    "    if node.type == 'BSDF_PRINCIPLED':\n"
                    "        alpha = node.inputs['Alpha'].is_linked\n"
                    "result = {'colorspace': found, 'alpha_linked': alpha}\n"
                )
            },
        )
        assert colors["ok"] is True, colors
        spaces = colors["result"]["colorspace"]
        assert spaces["Base Color"] == "sRGB", spaces
        assert spaces["Metallic"] == "Non-Color", spaces
        assert spaces["Roughness"] == "Non-Color", spaces
        assert spaces["Normal"] == "Non-Color", spaces
        assert colors["result"]["alpha_linked"] is False, colors["result"]

        qa = client.tool("blinder_qa_validate", {"preset": "web_gltf", "targets": ["Box"]})
        missing_hits = [item for item in qa["findings"] if item["code"] == "missing_texture"]
        assert missing_hits == [], missing_hits

        glb_path = f"{tmp}/textured.glb"
        client.tool(
            "blinder_export_asset",
            {"filepath": glb_path, "profile": "gltf_glb", "targets": ["Box"], "qa_strict": True, "qa_preset": "web_gltf"},
        )
        doc = glb_json(glb_path)
        images = doc.get("images") or []
        assert len(images) >= 2, images
        glb_bytes = open(glb_path, "rb").read()
        assert glb_bytes.count(b"\x89PNG\r\n\x1a\n") >= 1, "GLB does not embed a PNG"
        material = doc["materials"][0]
        assert material.get("alphaMode", "OPAQUE") == "OPAQUE", material
        pbr = material["pbrMetallicRoughness"]
        assert "baseColorTexture" in pbr, material
        assert "metallicRoughnessTexture" in pbr, material
        assert "normalTexture" in material, material

        usdz_path = f"{tmp}/textured.usdz"
        client.tool(
            "blinder_export_asset",
            {"filepath": usdz_path, "profile": "usd_arkit", "targets": ["Box"], "qa_strict": True, "qa_preset": "web_gltf"},
        )
        with zipfile.ZipFile(usdz_path) as package:
            payload = b"".join(package.read(name) for name in package.namelist())
        assert b"\x89PNG\r\n\x1a\n" in payload, "USDZ does not contain a PNG"
        assert b"base.png" in payload or b"BaseColor" in payload or b"base_color" in payload.lower(), "USDZ does not name the base color image"

        channel_paths = {
            "opacity_image": f"{tmp}/opacity.png",
            "ao_image": f"{tmp}/ao.png",
            "emission_image": f"{tmp}/emit.png",
            "clearcoat_image": f"{tmp}/coat.png",
            "sheen_image": f"{tmp}/sheen.png",
            "transmission_image": f"{tmp}/transmission.png",
            "specular_image": f"{tmp}/specular.png",
            "height_image": f"{tmp}/height.png",
            "normal_image": paths["normal_image"],
            "base_color_image": paths["base_color_image"],
            "metallic_image": paths["metallic_image"],
            "roughness_image": paths["roughness_image"],
        }
        for key, rgb in (
            ("opacity_image", (180, 180, 180)),
            ("ao_image", (200, 200, 200)),
            ("emission_image", (20, 200, 40)),
            ("clearcoat_image", (255, 255, 255)),
            ("sheen_image", (180, 40, 40)),
            ("transmission_image", (40, 40, 40)),
            ("specular_image", (128, 128, 128)),
            ("height_image", (90, 90, 90)),
        ):
            write_png(channel_paths[key], rgb)

        client.tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Channels",
                    "materials": {
                        "Full": {
                            "pbr": {
                                "base_color": [0.7, 0.7, 0.7, 1.0],
                                "metallic": 0.1,
                                "roughness": 0.4,
                                "alpha": 0.35,
                                "alpha_mode": "MASK",
                                "alpha_cutoff": 0.4,
                                "double_sided": False,
                                "emission_color": [0.2, 0.8, 0.1, 1.0],
                                "emission_strength": 1.5,
                                "specular": 0.3,
                                "coat": 0.6,
                                "sheen": 0.4,
                                "transmission": 0.25,
                                "normal_convention": "DIRECTX",
                                "uv_transform": {"location": [0.1, 0.2], "rotation": 0.0, "scale": [2.0, 2.0]},
                                **channel_paths,
                            }
                        }
                    },
                    "objects": [{"name": "Hero", "kind": "cube", "material": "Full"}],
                },
            },
        )
        graph = client.tool(
            "blinder_run_python",
            {
                "code": (
                    "mat = blinder.data.materials['Full']\n"
                    "types = sorted({node.type for node in mat.node_tree.nodes})\n"
                    "labels = sorted({node.label for node in mat.node_tree.nodes if node.label})\n"
                    "normal = next(node.image.filepath for node in mat.node_tree.nodes if node.label == 'Normal')\n"
                    "result = {'types': types, 'labels': labels, 'cull': mat.use_backface_culling, 'normal': normal}\n"
                )
            },
        )
        assert graph["ok"] is True, graph
        info = graph["result"]
        assert info["cull"] is True, info
        assert "DISPLACEMENT" in info["types"], info
        assert "MAPPING" in info["types"], info
        assert "glTF Material Output" in info["labels"], info
        assert info["normal"].endswith("_directx.png"), info

        full_glb = f"{tmp}/channels.glb"
        client.tool(
            "blinder_export_asset",
            {"filepath": full_glb, "profile": "gltf_glb", "targets": ["Hero"], "qa_enabled": False},
        )
        full_doc = glb_json(full_glb)
        full_mat = full_doc["materials"][0]
        assert full_mat.get("alphaMode") == "MASK", full_mat
        assert abs(float(full_mat.get("alphaCutoff", 0)) - 0.4) < 1e-4, full_mat
        assert full_mat.get("doubleSided") is not True, full_mat
        extensions = full_mat.get("extensions") or {}
        assert "KHR_materials_clearcoat" in extensions, extensions
        assert "KHR_materials_sheen" in extensions, extensions
        assert "KHR_materials_transmission" in extensions, extensions
        assert "KHR_materials_emissive_strength" in extensions or "emissiveFactor" in full_mat, full_mat
        assert "occlusionTexture" in full_mat, full_mat
        pbr_block = full_mat["pbrMetallicRoughness"]
        base_tex = pbr_block["baseColorTexture"]
        transform = (base_tex.get("extensions") or {}).get("KHR_texture_transform")
        assert transform and transform.get("scale") == [2.0, 2.0], base_tex

        baked = client.tool(
            "blinder_bake_pbr",
            {
                "target": "Hero",
                "output_dir": tmp,
                "maps": ["opacity", "emissive", "coat", "sheen", "height", "ao", "roughness", "metallic"],
                "width": 8,
                "height": 8,
                "samples": 1,
                "pack": "unity_mask",
                "device": "CPU",
            },
        )
        assert "opacity" in baked["maps"] and "height" in baked["maps"], baked["maps"]
        assert baked["packed"]["preset"] == "unity_mask", baked["packed"]
        assert baked["packed"]["channels"]["A"] == "smoothness", baked["packed"]

        usda_path = f"{tmp}/channels.usda"
        client.tool(
            "blinder_export_asset",
            {"filepath": usda_path, "profile": "usd_ascii", "targets": ["Hero"], "qa_enabled": False},
        )
        usda = open(usda_path, encoding="utf-8").read()
        for token in (
            "occlusion",
            "inputs:transmission",
            "inputs:sheen",
            "sheenColor",
            "displacement",
            "UsdTransform2d",
            "opacityThreshold",
        ):
            assert token in usda, token

        full_usdz = f"{tmp}/channels.usdz"
        client.tool(
            "blinder_export_asset",
            {"filepath": full_usdz, "profile": "usd_arkit", "targets": ["Hero"], "qa_enabled": False},
        )
        with zipfile.ZipFile(full_usdz) as package:
            names = " ".join(package.namelist())
        for filename in ("ao.png", "sheen.png", "height.png", "opacity.png", "normal_directx.png"):
            assert filename in names, names
        print(f"[PASS] test_pbr_texture_maps: glb images={len(images)}, channels exported, unity_mask packed")
    finally:
        client.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    test_pbr_texture_maps(args.blinder)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
