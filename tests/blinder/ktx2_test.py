#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""glTF KTX2 export keeps a PNG and adds KHR_texture_basisu.

The teapot gets a small generated texture. The gltf_ktx2 profile writes a
GLB whose JSON names both image/png and image/ktx2, and whose binary chunk
contains a KTX2 file. Re-import must restore a non-zero image. The USD
export of the same scene stays PNG.

Usage:
    python3 tests/blinder/ktx2_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import subprocess
import tempfile
import textwrap
from typing import Any


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MARKER = "BLINDER_KTX2_JSON:"
TEAPOT = os.path.join(REPO_ROOT, "tests", "scenes", "teapot", "Teapot.usd")
KTX2_MAGIC = bytes([0xAB, 0x4B, 0x54, 0x58, 0x20, 0x32, 0x30, 0xBB, 0x0D, 0x0A, 0x1A, 0x0A])


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def glb_chunks(path: str) -> tuple[dict[str, Any], bytes]:
    raw = open(path, "rb").read()
    if len(raw) < 20 or raw[:4] != b"glTF":
        raise AssertionError(f"{path} is not a GLB ({len(raw)} bytes)")
    doc: dict[str, Any] | None = None
    binary = b""
    offset = 12
    while offset + 8 <= len(raw):
        chunk_len, chunk_type = struct.unpack_from("<II", raw, offset)
        chunk = raw[offset + 8 : offset + 8 + chunk_len]
        offset += 8 + chunk_len
        if chunk_type == 0x4E4F534A:
            doc = json.loads(chunk)
        elif chunk_type == 0x004E4942:
            binary += chunk
    if doc is None:
        raise AssertionError(f"{path} has no JSON chunk")
    return doc, binary


def test_ktx2_roundtrip(blinder_bin: str) -> None:
    out = tempfile.mkdtemp(prefix="blinder_ktx2_out_")
    tmp = tempfile.mkdtemp(prefix="blinder_ktx2_")
    try:
        script_path = os.path.join(tmp, "script.py")
        source = f"""
            import json
            import os
            import blinder
            from blinder.api import import_asset
            from blinder.export import export_asset

            OUT = {out!r}
            imported = import_asset({TEAPOT!r})
            meshes = [obj for obj in imported if obj.type == "MESH"]
            if not meshes:
                raise RuntimeError("teapot import produced no mesh")

            img = blinder.data.images.new("TeapotClay", 8, 8, alpha=True)
            img.pixels = [0.2, 0.55, 0.85, 1.0] * (8 * 8)
            png_path = os.path.join(OUT, "teapot_clay.png")
            img.filepath_raw = png_path
            img.file_format = "PNG"
            img.save()

            mat = blinder.data.materials.new("TeapotClay")
            mat.use_nodes = True
            tree = mat.node_tree
            bsdf = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
            tex = tree.nodes.new("ShaderNodeTexImage")
            tex.image = img
            tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
            for obj in meshes:
                while obj.data.materials:
                    obj.data.materials.pop(index=0)
                obj.data.materials.append(mat)

            glb_path = os.path.join(OUT, "teapot_ktx2.glb")
            usd_path = os.path.join(OUT, "teapot_png.usda")
            glb = export_asset(glb_path, profile="gltf_ktx2", targets=meshes, qa_enabled=False)
            usd = export_asset(usd_path, profile="usd_ascii", targets=meshes, qa_enabled=False)

            before = {{image.name for image in blinder.data.images}}
            reimported = import_asset(glb_path)
            pixels = []
            for obj in reimported:
                if obj.type != "MESH" or not obj.data.materials:
                    continue
                for slot in obj.data.materials:
                    if slot is None or slot.node_tree is None:
                        continue
                    for node in slot.node_tree.nodes:
                        image = getattr(node, "image", None)
                        if image is None or image.name in before or image.size[0] <= 0:
                            continue
                        sample = list(image.pixels[:4])
                        pixels.append({{"name": image.name, "size": list(image.size), "pixel": sample}})

            print({MARKER!r} + json.dumps({{
                "glb": glb_path,
                "usd": usd_path,
                "glb_images": glb.get("image_count"),
                "usd_images": usd.get("image_count"),
                "reimported_pixels": pixels,
            }}))
        """
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent(source).lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path])
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        data = extract_json_marker(proc.stdout)
        doc, binary = glb_chunks(data["glb"])
        images = doc.get("images") or []
        mimes = sorted(image.get("mimeType") for image in images)
        assert "image/png" in mimes, mimes
        assert "image/ktx2" in mimes, mimes
        textures = doc.get("textures") or []
        basisu = [
            tex.get("extensions", {}).get("KHR_texture_basisu")
            for tex in textures
            if "KHR_texture_basisu" in (tex.get("extensions") or {})
        ]
        assert basisu, textures
        assert all(isinstance(item.get("source"), int) for item in basisu), basisu
        assert KTX2_MAGIC in binary, "GLB binary chunk has no KTX2 file"
        assert data["reimported_pixels"], data
        assert any(sum(sample["pixel"][:3]) > 0 for sample in data["reimported_pixels"]), data

        usd_text = open(data["usd"], encoding="utf-8", errors="replace").read()
        assert usd_text.startswith("#usda"), usd_text[:40]
        lowered = usd_text.lower()
        assert "ktx" not in lowered, "USD export wrote a KTX texture"
        assert ".png" in lowered, usd_text[-400:]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(out, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the glTF KTX2 teapot round-trip.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_ktx2_roundtrip(args.blinder_bin)
    print("[PASS] ktx2_test")


if __name__ == "__main__":
    main()
