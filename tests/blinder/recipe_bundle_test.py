#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Portable snapshot of the handoff lamp, including UDIM tiles.

Usage:
    python3 tests/blinder/recipe_bundle_test.py /path/to/blinder
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path
from typing import Any


FIXTURE = Path(__file__).resolve().parent / "fixtures" / "task_lamp.blinder.json"
BLOB_RE_PREFIX = "resources/"


def write_png(path: Path, rgb: tuple[int, int, int]) -> None:
    width = height = 2
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    path.write_bytes(png)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def glb_json(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    if len(raw) < 20 or raw[:4] != b"glTF":
        raise AssertionError(f"export is not a GLB ({len(raw)} bytes)")
    offset = 12
    while offset + 8 <= len(raw):
        chunk_len, chunk_type = struct.unpack_from("<II", raw, offset)
        chunk = raw[offset + 8 : offset + 8 + chunk_len]
        offset += 8 + chunk_len
        if chunk_type == 0x4E4F534A:
            document = json.loads(chunk)
            if isinstance(document, dict):
                return document
    raise AssertionError("export has no glTF JSON chunk")


def write_glb(path: Path, document: dict[str, Any]) -> None:
    payload = json.dumps(document).encode("utf-8")
    payload += b" " * ((4 - len(payload) % 4) % 4)
    header = struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(payload))
    path.write_bytes(header + struct.pack("<II", len(payload), 0x4E4F534A) + payload)


def external_uris(document: Any, found: list[str]) -> None:
    if isinstance(document, dict):
        uri = document.get("uri")
        if isinstance(uri, str) and not uri.startswith("data:"):
            found.append(uri)
        for value in document.values():
            external_uris(value, found)
    elif isinstance(document, list):
        for value in document:
            external_uris(value, found)


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "240", "--no-python"],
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
        response = json.loads(line)
        assert response.get("id") == self._id, response
        return response

    def notify(self, method: str) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any] | None = None, *, expect_error: bool = False) -> dict[str, Any]:
        response = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in response, response
        result = response["result"]
        payload = json.loads(result["content"][0]["text"])
        if expect_error:
            assert result["isError"] is True, payload
        else:
            assert result["isError"] is False, payload
        return payload

    def read_resource(self, uri: str) -> dict[str, Any]:
        response = self.call("resources/read", {"uri": uri})
        assert "result" in response, response
        return json.loads(response["result"]["contents"][0]["text"])

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                if self.proc.stdin is not None and not self.proc.stdin.closed:
                    self.proc.stdin.close()
                self.proc.wait(timeout=15)
            except Exception:
                self.proc.kill()
                self.proc.wait(timeout=10)


def files_of(root: Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*") if path.is_file())


def resource_for(manifest: dict[str, Any], role: str, material: str | None = None) -> dict[str, Any]:
    matches = []
    for item in manifest["resources"]:
        for use in item["uses"]:
            if use.get("role") == role and use.get("material") == material and "udim" not in use:
                matches.append(item)
    assert len(matches) == 1, (role, material, manifest["resources"])
    return matches[0]


def assert_bundle_files(bundle: Path, manifest: dict[str, Any], source_root: str) -> None:
    scene_path = bundle / "scene.blinder.json"
    manifest_path = bundle / "resources.json"
    scene_text = scene_path.read_text(encoding="utf-8")
    manifest_text = manifest_path.read_text(encoding="utf-8")
    assert source_root not in scene_text and source_root not in manifest_text
    assert "/materials/" not in manifest_text
    assert "props/bulb.glb" in scene_text
    assert "kits/lamp.socket" in scene_text
    assert "props/bulb.glb" not in manifest_text
    for path in bundle.rglob("*"):
        assert not path.is_symlink()
    assert sha256_file(scene_path) == manifest["scene_sha256"]
    scene = json.loads(scene_text)
    assert scene["name"] == "ArticulatedLamp"
    assert scene["exports"] == []
    assert [node["id"] for node in scene["runtime"]["nodes"]] == [
        "lamp.base", "lamp.stand", "lamp.pivot", "lamp.head", "lamp.socket",
    ]
    assert scene["runtime"]["scene"]["id"] == "lamp"
    assert scene["runtime"]["scene"]["components"]["game:kit"] == "kits/lamp.socket"
    socket = scene["runtime"]["nodes"][4]["components"]["game:socket"]
    assert socket["accepts"] == "bulb" and socket["asset"] == "props/bulb.glb"
    base = next(obj for obj in scene["objects"] if obj["name"] == "Base")
    shade = next(obj for obj in scene["objects"] if obj["name"] == "Shade")
    assert base["kind"] == "cylinder" and base["params"]["radius"] == 0.09 and base["material"] == "Enamel"
    assert shade["kind"] == "cone" and shade["parent"] == "Hinge" and shade["material"] == "ShadeTiles"
    clip = scene["animation"][0]
    assert clip["target"] == "Hinge" and clip["frame_start"] == 1 and clip["frame_end"] == 25
    assert clip["keyframes"][0]["frame"] == 1
    assert clip["keyframes"][1]["frame"] == 25
    assert clip["keyframes"][1]["rotation_degrees"][1] == 60
    enamel = scene["materials"]["Enamel"]["pbr"]
    assert enamel["base_color_image"].startswith(BLOB_RE_PREFIX)
    assert enamel["metallic_image"] == enamel["base_color_image"]
    assert enamel["roughness_image"].startswith(BLOB_RE_PREFIX)
    assert enamel["roughness_image"] != enamel["base_color_image"]
    group = manifest["udim_groups"][0]
    assert scene["materials"]["ShadeTiles"]["pbr"]["base_color_image"]["path"] == group["path"]
    assert scene["materials"]["ShadeTiles"]["pbr"]["base_color_image"]["udim"] == [1001, 1002]
    assert scene["materials"]["ShadeTilesShared"]["pbr"]["base_color_image"] == group["path"]
    assert scene["lighting"]["hdri_path"].startswith(BLOB_RE_PREFIX)
    bulb = next(obj for obj in scene["objects"] if obj["name"] == "Bulb")
    assert bulb["kind"] == "import" and bulb["filepath"].endswith(".glb")
    assert "maps/enamel.png" not in scene_text
    assert "tiles/shade.<UDIM>.png" not in scene_text
    assert "assets/bulb.glb" not in scene_text
    for item in manifest["resources"]:
        blob = bundle / item["path"]
        assert blob.is_file()
        assert sha256_file(blob) == item["sha256"] == Path(item["path"]).stem
        assert blob.stat().st_size == item["bytes"]
        assert "pointer" not in json.dumps(item["uses"])
    assert [tile["tile"] for tile in group["tiles"]] == [1001, 1002]
    ext = Path(group["path"]).suffix
    group_dir = group["path"].split("/")[2]
    for tile in group["tiles"]:
        link = bundle / "resources" / "udim" / group_dir / f"{tile['tile']}{ext}"
        blob = bundle / tile["path"]
        assert sha256_file(link) == tile["sha256"]
        assert link.stat().st_ino == blob.stat().st_ino
    assert {use["material"] for use in group["uses"]} == {"ShadeTiles", "ShadeTilesShared"}
    assert manifest["omissions"] == [{
        "kind": "exports",
        "count": 1,
        "loss": (
            "Scheduled exports were omitted. Their destinations are not copied, "
            "and loading this bundle does not run them."
        ),
        "profiles": ["gltf_glb"],
    }]
    assert manifest["reused"] == 3


def test_recipe_bundle(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    root = Path(tempfile.mkdtemp(prefix="blinder_recipe_bundle_"))
    src = root / "src"
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "recipe-bundle", "version": "1"},
            },
        )
        assert "result" in init, init
        client.notify("notifications/initialized")
        listed = client.call("tools/list")
        tool = next(item for item in listed["result"]["tools"] if item["name"] == "blinder_bundle_recipe")
        assert tool["inputSchema"]["additionalProperties"] is False
        assert set(tool["inputSchema"]["required"]) == {"filepath", "output_dir"}
        assert "expected_sha256" in tool["inputSchema"]["properties"]
        disabled = client.tool("blinder_run_python", {"code": "result = 1"}, expect_error=True)
        assert "disabled" in disabled["error"]

        src.mkdir()
        (src / "maps").mkdir()
        (src / "tiles").mkdir()
        (src / "assets").mkdir()
        (src / "env").mkdir()
        write_png(src / "maps" / "enamel.png", (180, 40, 30))
        shutil.copyfile(src / "maps" / "enamel.png", src / "maps" / "enamel_copy.png")
        write_png(src / "maps" / "rough.png", (20, 20, 20))
        write_png(src / "tiles" / "shade.1001.png", (200, 100, 20))
        write_png(src / "tiles" / "shade.1002.png", (20, 80, 160))
        write_png(src / "env" / "studio.png", (10, 40, 80))
        bulb_path = src / "assets" / "bulb.glb"
        client.tool(
            "blinder_compile_scene",
            {"clear": True, "spec": {"schema_version": "1.0", "name": "Bulb", "objects": [
                {"name": "Cube", "kind": "cube", "params": {"size": 0.04}},
            ]}},
        )
        client.tool(
            "blinder_export_asset",
            {"filepath": str(bulb_path), "profile": "gltf_glb", "targets": ["Cube"], "qa_enabled": False},
        )
        uris: list[str] = []
        external_uris(glb_json(bulb_path), uris)
        assert uris == [], uris

        lamp = json.loads(FIXTURE.read_text(encoding="utf-8"))
        lamp["runtime"]["scene"]["components"]["game:kit"] = "kits/lamp.socket"
        lamp["runtime"]["nodes"][4]["components"]["game:socket"]["asset"] = "props/bulb.glb"
        lamp["materials"]["Enamel"]["pbr"].update({
            "base_color_image": "maps/enamel.png",
            "metallic_image": str(src / "maps" / "enamel_copy.png"),
            "roughness_image": str(src / "maps" / "rough.png"),
        })
        lamp["materials"]["ShadeTiles"] = {"pbr": {"roughness": 0.4, "base_color_image": {
            "path": "tiles/shade.<UDIM>.png", "udim": [1001, 1002],
        }}}
        lamp["materials"]["ShadeTilesShared"] = {"pbr": {
            "roughness": 0.4, "udim": [1001, 1002], "base_color_image": "tiles/shade.<UDIM>.png",
        }}
        next(obj for obj in lamp["objects"] if obj["name"] == "Shade")["material"] = "ShadeTiles"
        lamp["objects"].append({
            "name": "Bulb", "kind": "import", "filepath": "assets/bulb.glb", "location": [0.075, 0, 0.42],
        })
        lamp["lighting"] = {"preset": "hdri_environment", "hdri_path": str(src / "env" / "studio.png")}
        lamp["exports"] = [{"filepath": str(src / "out" / "lamp.glb"), "profile": "gltf_glb"}]
        recipe = src / "lamp.blinder.json"
        recipe.write_text(json.dumps(lamp, indent=2) + "\n", encoding="utf-8")
        source_sha = sha256_file(recipe)
        original_recipe = recipe.read_bytes()

        first = root / "bundle"
        bundled = client.tool("blinder_bundle_recipe", {
            "filepath": str(recipe), "output_dir": str(first), "expected_sha256": source_sha,
        })
        assert bundled["source_sha256"] == source_sha
        assert bundled["reused"] == 3
        manifest = json.loads((first / "resources.json").read_text(encoding="utf-8"))
        assert manifest["format"] == "blinder.recipe_bundle/1"
        assert manifest["source_sha256"] == source_sha
        assert manifest["scene_sha256"] == bundled["scene_sha256"]
        assert_bundle_files(first, manifest, str(src))
        paint = resource_for(manifest, "base_color_image", "Enamel")
        metal = resource_for(manifest, "metallic_image", "Enamel")
        assert paint["sha256"] == metal["sha256"]
        assert recipe.read_bytes() == original_recipe

        second = root / "bundle_again"
        client.tool("blinder_bundle_recipe", {
            "filepath": str(recipe), "output_dir": str(second), "expected_sha256": source_sha,
        })
        assert (first / "scene.blinder.json").read_bytes() == (second / "scene.blinder.json").read_bytes()
        assert (first / "resources.json").read_bytes() == (second / "resources.json").read_bytes()
        assert files_of(first) == files_of(second)

        write_png(src / "maps" / "enamel.png", (10, 180, 40))
        assert sha256_file(recipe) == source_sha
        third = root / "bundle_changed"
        changed = client.tool("blinder_bundle_recipe", {
            "filepath": str(recipe), "output_dir": str(third), "expected_sha256": source_sha,
        })
        changed_manifest = json.loads((third / "resources.json").read_text(encoding="utf-8"))
        changed_paint = resource_for(changed_manifest, "base_color_image", "Enamel")
        changed_metal = resource_for(changed_manifest, "metallic_image", "Enamel")
        assert changed_paint["sha256"] != paint["sha256"]
        assert changed_metal["sha256"] == metal["sha256"]
        assert changed["reused"] == 2
        assert sha256_file(first / paint["path"]) == paint["sha256"]

        missing = root / "missing_out"
        missing_recipe = src / "missing.blinder.json"
        missing_doc = json.loads(recipe.read_text(encoding="utf-8"))
        missing_doc["lighting"]["hdri_path"] = "env/missing.png"
        missing_recipe.write_text(json.dumps(missing_doc), encoding="utf-8")
        missing_error = client.tool(
            "blinder_bundle_recipe",
            {"filepath": str(missing_recipe), "output_dir": str(missing)},
            expect_error=True,
        )
        assert "does not exist" in missing_error["error"], missing_error["error"]
        assert not missing.exists()

        bad = root / "bad_hash"
        flipped = ("0" if source_sha[0] != "0" else "1") + source_sha[1:]
        bad_error = client.tool(
            "blinder_bundle_recipe",
            {"filepath": str(recipe), "output_dir": str(bad), "expected_sha256": flipped},
            expect_error=True,
        )
        assert "changed" in bad_error["error"] and not bad.exists()
        digest_error = client.tool(
            "blinder_bundle_recipe",
            {"filepath": str(recipe), "output_dir": str(root / "bad_digest"), "expected_sha256": "zz" + source_sha[2:]},
            expect_error=True,
        )
        assert "SHA-256" in digest_error["error"] and not (root / "bad_digest").exists()

        occupied = root / "occupied"
        occupied.mkdir()
        (occupied / "keep.txt").write_text("keep", encoding="utf-8")
        occupied_error = client.tool(
            "blinder_bundle_recipe",
            {"filepath": str(recipe), "output_dir": str(occupied), "expected_sha256": source_sha},
            expect_error=True,
        )
        assert "already exists" in occupied_error["error"]
        assert (occupied / "keep.txt").read_text(encoding="utf-8") == "keep"
        assert not (occupied / "scene.blinder.json").exists()

        stray = root / "stray.blinder.json"
        stray.write_text(json.dumps({
            "schema_version": "1.0",
            "objects": [{"name": "Base", "kind": "cube", "filepath": "props/base.obj"}],
        }), encoding="utf-8")
        stray_error = client.tool(
            "blinder_bundle_recipe", {"filepath": str(stray), "output_dir": str(root / "stray_out")}, expect_error=True,
        )
        assert "not a supported input" in stray_error["error"] and not (root / "stray_out").exists()

        graph = root / "graph.blinder.json"
        graph.write_text(json.dumps({
            "schema_version": "1.0",
            "materials": {"Paint": {"graph": {"nodes": [
                {"type": "ShaderNodeTexImage", "image": "maps/enamel.png"},
            ], "links": []}}},
            "objects": [{"name": "Base", "kind": "cube", "material": "Paint"}],
        }), encoding="utf-8")
        graph_error = client.tool(
            "blinder_bundle_recipe", {"filepath": str(graph), "output_dir": str(root / "graph_out")}, expect_error=True,
        )
        assert "could not be resolved" in graph_error["error"] and not (root / "graph_out").exists()

        graph_ok_dir = src / "graph_ok"
        graph_ok_dir.mkdir()
        write_png(graph_ok_dir / "enamel.png", (180, 40, 30))
        graph_ok = graph_ok_dir / "graph.blinder.json"
        graph_ok.write_text(json.dumps({
            "schema_version": "1.0",
            "materials": {"Paint": {"graph": {"nodes": [
                {"type": "ShaderNodeTexImage", "name": "Image", "image": "enamel.png"},
            ], "links": []}}},
            "objects": [{"name": "Base", "kind": "cube", "material": "Paint"}],
        }), encoding="utf-8")
        graph_bundle = root / "graph_ok_out"
        client.tool("blinder_bundle_recipe", {"filepath": str(graph_ok), "output_dir": str(graph_bundle)})
        graph_scene = json.loads((graph_bundle / "scene.blinder.json").read_text(encoding="utf-8"))
        bundled_image = graph_scene["materials"]["Paint"]["graph"]["nodes"][0]["image"]
        assert bundled_image.startswith("resources/"), bundled_image
        assert (graph_bundle / bundled_image).is_file()

        obj_path = root / "bulb.obj"
        obj_path.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
        obj_recipe = root / "obj.blinder.json"
        obj_recipe.write_text(json.dumps({
            "schema_version": "1.0", "name": "obj",
            "objects": [{"name": "Bulb", "kind": "import", "filepath": "bulb.obj"}],
        }), encoding="utf-8")
        obj_error = client.tool(
            "blinder_bundle_recipe",
            {"filepath": str(obj_recipe), "output_dir": str(root / "obj_out")},
            expect_error=True,
        )
        assert "self-contained GLB" in obj_error["error"] and not (root / "obj_out").exists()

        uri_glb = root / "external.glb"
        write_glb(uri_glb, {"asset": {"version": "2.0"}, "images": [{"uri": "tex.png"}]})
        uri_recipe = root / "uri.blinder.json"
        uri_recipe.write_text(json.dumps({
            "schema_version": "1.0", "name": "uri",
            "objects": [{"name": "Bulb", "kind": "import", "filepath": str(uri_glb)}],
        }), encoding="utf-8")
        uri_error = client.tool(
            "blinder_bundle_recipe",
            {"filepath": str(uri_recipe), "output_dir": str(root / "uri_out")},
            expect_error=True,
        )
        assert "not self-contained" in uri_error["error"] and not (root / "uri_out").exists()

        moved = root / "relocated"
        shutil.move(first, moved)
        shutil.rmtree(src)
        assert not src.exists()
        loaded = client.tool("blinder_load_scene", {"filepath": str(moved / "scene.blinder.json"), "clear": True})
        assert "Base" in loaded["objects_created"] and "Shade" in loaded["objects_created"]
        summary = client.tool("blinder_scene_summary", {})
        names = {item["name"] for item in summary["objects"]}
        assert {"Base", "Hinge", "Shade", "Bulb"} <= names
        extracted = client.read_resource("blinder://scene/ir")
        assert extracted["runtime"]["scene"]["id"] == "lamp"
        assert [node["id"] for node in extracted["runtime"]["nodes"]] == [
            "lamp.base", "lamp.stand", "lamp.pivot", "lamp.head", "lamp.socket",
        ]
        assert extracted["runtime"]["nodes"][4]["components"]["game:socket"]["asset"] == "props/bulb.glb"
        extracted_paint = extracted["materials"]["Enamel"]["pbr"]["base_color_image"]
        assert str(extracted_paint).startswith("resources/")
        exported = moved / "base.glb"
        client.tool("blinder_export_asset", {
            "filepath": str(exported), "profile": "gltf_glb", "targets": ["Base"],
            "qa_strict": True, "qa_preset": "web_gltf",
        })
        exported_doc = glb_json(exported)
        assert b"\x89PNG\r\n\x1a\n" in exported.read_bytes()
        assert "baseColorTexture" in exported_doc["materials"][0]["pbrMetallicRoughness"]
        print(
            f"recipe bundle ok resources={len(manifest['resources'])} udim={len(manifest['udim_groups'])} "
            f"reused={manifest['reused']} scene_sha={manifest['scene_sha256']} source_sha={source_sha}"
        )
    finally:
        client.close()
        shutil.rmtree(root, ignore_errors=True)


def main() -> None:
    import sys

    if len(sys.argv) != 2:
        raise SystemExit("usage: recipe_bundle_test.py /path/to/blinder")
    test_recipe_bundle(sys.argv[1])


if __name__ == "__main__":
    main()
